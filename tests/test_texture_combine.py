"""blendertk.uv_utils.texture_combine headless test -- TextureCombine (in-place combine).
Run: blender --background --factory-startup --python blendertk/tests/test_texture_combine.py

Mirror of mayatk's ``test_texture_combine``: the plan and pack arithmetic is pinned in
pythontk's ``test_uv_combine``; this covers what the Blender adapter adds -- gathering
islands per material (corners welded into UV points), the in-place write-back (no
duplicated meshes, no lasting UV map), the transfer into one material, linked duplicates,
restore / re-combine / update, and the lightmap consolidation. The law, **no face shows
anything else after a restore**, is measured here on Blender's own meshes, whatever was
done to them since the combine. Plus what only Blender needs: the emptied material slots go
(an FBX ships every slot) while the source materials keep a fake user until the combine is
restored or forgotten.
"""

import base64
import functools
import os
import random
import shutil
import sys
import traceback
import zlib
from pathlib import Path
from unittest import mock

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
    import numpy as np
    import blendertk as btk

    btk.CoreUtils.ensure_image_deps()  # Blender ships no Pillow
    from PIL import Image
    import pythontk as ptk
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords
    from blendertk.uv_utils.texture_combine.texture_combine import TextureCombine
    from blendertk.uv_utils.texture_transfer import TextureTransfer

    artifacts = ptk.TempArtifacts("texture_combine_btk_test", policy="scoped")
    tmp = artifacts.dir_path()
    out_dir = os.path.join(tmp, "out").replace("\\", "/")

    def image(name, rgb, size=32):
        path = os.path.join(tmp, name).replace("\\", "/")
        Image.fromarray(np.full((size, size, 3), rgb, np.uint8)).save(path)
        return path

    red = image("red.png", (255, 0, 0))
    blue = image("blue.png", (0, 0, 255))

    def reset():
        if bpy.context.view_layer.objects.active is not None and (
            bpy.context.view_layer.objects.active.mode != "OBJECT"
        ):
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for coll in (
            bpy.data.meshes,
            bpy.data.materials,
            bpy.data.images,
            bpy.data.libraries,
        ):
            for item in list(coll):
                coll.remove(item)
        shutil.rmtree(out_dir, ignore_errors=True)
        TextureCombine.HOST.save_records([])
        TextureCombine.HOST.save_records({}, released=True)
        LightmapRecords.revert()

    def loop_uvs(o, name="UVMap"):
        return TextureTransfer._uv_layer_vectors(o.data, name).astype(np.float64)

    def set_loop_uvs(o, values, name="UVMap"):
        TextureCombine.HOST._set_loop_uvs(o.data.uv_layers[name], values)
        o.data.update()

    def plane(name, x=0.0, uv_scale=1.0):
        bpy.ops.mesh.primitive_plane_add(size=1, location=(x, 0, 0))
        o = bpy.context.active_object
        o.name = name
        o.data.name = name
        if uv_scale != 1.0:
            set_loop_uvs(o, loop_uvs(o) * uv_scale)
        return o

    def material(name, texture):
        mat = bpy.data.materials.new(name)
        btk.MatUtils.get_node_tree(mat, create=True)
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(texture)
        mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        return mat

    def wear(objects, mat):
        for o in objects:
            o.data.materials.clear()
            o.data.materials.append(mat)

    def scene():
        """Two materials; plane A2 is a stacked copy of A1 (same UVs)."""
        a1, a2, b = plane("A1", 0), plane("A2", 2), plane("B", 4)
        wear([a1, a2], material("matA", red))
        wear([b], material("matB", blue))
        return a1, a2, b

    def strip(name, mats, index=(0, 0, 0), us=(0.0, 0.3, 0.6, 0.9)):
        """One UV island of a quad per *index*, left to right, its edges at *us*."""
        n = len(index)
        me = bpy.data.meshes.new(name)
        me.from_pydata(
            [(i, y, 0) for y in (0, 1) for i in range(n + 1)],
            [],
            [(i, i + 1, i + n + 2, i + n + 1) for i in range(n)],
        )
        me.uv_layers.new(name="UVMap")
        o = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(o)
        verts = [me.vertices[lp.vertex_index].co for lp in me.loops]
        set_loop_uvs(o, np.array([(us[int(v[0])], v[1] * 0.3) for v in verts]))
        for mat in mats:
            me.materials.append(mat)
        me.polygons.foreach_set("material_index", np.array(index, np.int32))
        me.update()
        return o

    def cut_face(o):
        import bmesh

        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES")
        bm.to_mesh(o.data)
        bm.free()

    def wearing(o):
        """Each face's material, a linked one by its full name."""
        return [o.material_slots[p.material_index].material for p in o.data.polygons]

    def full_names(o):
        return [m.name_full for m in wearing(o)]

    def colors(o):
        """What each face samples of the material it wears, as ``r`` or ``b``."""
        uvs, out = loop_uvs(o), []
        for p, mat in zip(o.data.polygons, wearing(o)):
            at = uvs[list(p.loop_indices)].mean(0)
            rgb = sample(TextureTransfer.material_maps(mat)["baseColor"], at)
            out.append("rgb"[int(np.argmax(rgb))])
        return "".join(out)

    def attempt(fn):
        """*fn*'s result, or what it raised."""
        try:
            return fn()
        except Exception as error:  # noqa: BLE001 -- the check's detail
            return error

    def worn(o):
        return {
            o.material_slots[p.material_index].material.name
            for p in o.data.polygons
            if o.material_slots[p.material_index].material is not None
        }

    def combine(objects, **kwargs):
        kwargs.setdefault("map_size", 64)
        kwargs.setdefault("padding", 2)
        kwargs.setdefault("supersample", 1)
        kwargs.setdefault("output_dir", out_dir)
        kwargs.setdefault("name", "kit")
        kwargs.setdefault("sizing", "density")
        return TextureCombine(log_level="WARNING").combine(objects, **kwargs)

    def sample(path, uv):
        img = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32)
        h, w = img.shape[:2]
        x = min(w - 1, int(uv[0] * w))
        y = min(h - 1, int((1.0 - uv[1]) * h))
        return img[y, x]

    def span(o):
        return float(np.ptp(loop_uvs(o), axis=0).max())

    def raises(fn):
        try:
            fn()
        except ValueError:
            return True
        return False
    # ---- the UV points and their islands ----------------------------------
    reset()
    me = bpy.data.meshes.new("grid")  # two quads sharing an edge
    me.from_pydata(
        [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)],
        [],
        [(0, 1, 4, 3), (1, 2, 5, 4)],
    )
    me.uv_layers.new(name="UVMap")
    grid = bpy.data.objects.new("grid", me)
    bpy.context.collection.objects.link(grid)
    corner_verts = np.array([lp.vertex_index for lp in me.loops])
    co = np.array([me.vertices[i].co[:2] for i in corner_verts])
    set_loop_uvs(grid, co / (2.0, 1.0))
    read = TextureCombine.HOST.read_mesh(grid)
    check(
        "corners at one vertex with one UV weld into one point",
        len(read["uvs"]) == 6 and len(np.unique(read["shell_ids"])) == 1,
        f"points={len(read['uvs'])} shells={np.unique(read['shell_ids'])}",
    )
    uv = loop_uvs(grid)
    first_face = np.arange(4)  # the first quad's corners
    uv[first_face] += (2.0, 0.0)  # cut along the shared edge: two islands
    set_loop_uvs(grid, uv)
    read = TextureCombine.HOST.read_mesh(grid)
    check(
        "a UV seam splits the mesh into two islands",
        len(read["uvs"]) == 8 and len(np.unique(read["shell_ids"])) == 2,
        f"points={len(read['uvs'])} shells={np.unique(read['shell_ids'])}",
    )
    # Island by island, the way a pack moves them: the cut-off island crosses
    # to the other side of its neighbor, so ordering points by coordinate
    # would number the seam's points the other way round.
    moved = read["uvs"].copy()
    cut = read["shell_ids"] == read["shell_ids"][read["uv_ids"][0]]
    moved[cut] += (-3.0, 0.5)
    set_loop_uvs(grid, moved[read["uv_ids"]])
    again = TextureCombine.HOST.read_mesh(grid)
    check(
        "a moved layout welds into the same points (the record's key)",
        np.array_equal(again["uv_ids"], read["uv_ids"]) and len(again["uvs"]) == len(read["uvs"]),
        f"{again['uv_ids']} vs {read['uv_ids']}",
    )

    # ---- combine in place: one material, stacks kept ----------------------
    reset()
    a1, a2, b = scene()
    maps_before = [uv.name for uv in a1.data.uv_layers]
    result = combine([a1, a2, b])
    check(
        "every combined mesh wears one material",
        len({frozenset(worn(o)) for o in (a1, a2, b)}) == 1 and len(worn(a1)) == 1,
        [worn(o) for o in (a1, a2, b)],
    )
    check(
        "the emptied source slots are gone (one slot each)",
        all(len(o.material_slots) == 1 for o in (a1, a2, b)),
        [len(o.material_slots) for o in (a1, a2, b)],
    )
    check(
        "no UV map outlives the call",
        [uv.name for uv in a1.data.uv_layers] == maps_before,
        [uv.name for uv in a1.data.uv_layers],
    )
    check(
        "nothing duplicated",
        len([o for o in bpy.data.objects if o.type == "MESH"]) == 3,
        len(bpy.data.objects),
    )
    ua1, ua2, ub = loop_uvs(a1), loop_uvs(a2), loop_uvs(b)
    check(
        "the stack stays stacked",
        np.allclose(ua1, ua2, atol=1e-6),
        f"{ua1.tolist()} vs {ua2.tolist()}",
    )
    check(
        "the packed layout is inside 0-1",
        all((u >= -1e-6).all() and (u <= 1 + 1e-6).all() for u in (ua1, ub)),
    )
    apart = (ua1.max(0) <= ub.min(0) + 1e-6).any() or (
        ub.max(0) <= ua1.min(0) + 1e-6
    ).any()
    check("the two materials' islands do not overlap", bool(apart))
    color = result["maps"].get("baseColor", "")
    check(
        "the atlas reads each source through its island",
        os.path.isfile(color)
        and sample(color, ua1.mean(0))[0] > 200
        and sample(color, ub.mean(0))[2] > 200,
        color,
    )
    check(
        "the result names the combine's material",
        result["material"] == "kit" and worn(a1) == {"kit"},
        result["material"],
    )
    check(
        "the source materials keep a fake user while recorded",
        all(bpy.data.materials[m].use_fake_user for m in ("matA", "matB"))
        and sorted(TextureCombine.entry("kit")["kept"]) == ["matA", "matB"],
        TextureCombine.entry("kit").get("kept"),
    )
    check("names lists the combine", TextureCombine.names() == ["kit"])
    check("owner finds it from a member", TextureCombine.owner([b]) == "kit")

    # ---- restore is exact --------------------------------------------------
    reset()
    a1, a2, b = scene()
    before = {o.name: loop_uvs(o).astype(np.float32) for o in (a1, a2, b)}
    combine([a1, a2, b])
    restored = TextureCombine(log_level="WARNING").restore("kit")
    check("restore returns every member", set(restored) == {"A1", "A2", "B"}, restored)
    check(
        "restore puts the original UVs back exactly",
        all(np.allclose(loop_uvs(o), before[o.name], atol=1e-7) for o in (a1, a2, b)),
    )
    check(
        "restore puts the original materials back, slots compact",
        worn(a1) == {"matA"}
        and worn(b) == {"matB"}
        and all(len(o.material_slots) == 1 for o in (a1, a2, b)),
        [(worn(o), len(o.material_slots)) for o in (a1, a2, b)],
    )
    check(
        "restore releases the fake users and forgets the combine",
        not bpy.data.materials["matA"].use_fake_user and TextureCombine.names() == [],
    )

    # ---- inputs_for rebuilds the pre-combine state ------------------------
    reset()
    a1, a2, b = scene()
    gathered = TextureCombine().gather([a1, a2, b])
    combine([a1, a2, b])
    after = TextureCombine().inputs_for("kit")
    check(
        "inputs_for reads the ORIGINAL materials",
        set(after.sources) == {"matA", "matB"},
        set(after.sources),
    )
    check(
        "inputs_for reads the original islands and UVs",
        len(after.shells) == len(gathered.shells)
        and all(
            np.allclose(after.shapes[k]["uvs"], r["uvs"], atol=1e-6)
            for k, r in gathered.shapes.items()
        ),
    )

    # ---- re-combine: a revised source into the same layout ----------------
    reset()
    a1, a2, b = scene()
    result = combine([a1, a2, b])
    layout = loop_uvs(a1)
    check("a fresh combine is not stale", TextureCombine.stale("kit") == [])
    image("red.png", (0, 255, 0))  # the source revised: now green
    os.utime(red, None)
    check(
        "a revised source map is stale",
        red in TextureCombine.stale("kit"),
        TextureCombine.stale("kit"),
    )
    try:
        again = TextureCombine(log_level="WARNING").recombine("kit")
    except Exception as error:  # noqa: BLE001 -- reported as the check's detail
        again = {"maps": {}, "error": repr(error)}
    check(
        "recombine keeps the layout and the map's path",
        np.allclose(loop_uvs(a1), layout, atol=1e-7)
        and again["maps"].get("baseColor") == result["maps"]["baseColor"],
        again.get("error", again["maps"]),
    )
    check(
        "recombine reads the revised source through the recorded material",
        bool(again["maps"])
        and sample(again["maps"]["baseColor"], layout.mean(0))[1] > 200,
        again.get("error", ""),
    )
    check(
        "recombine refreshes the stamps",
        bool(again["maps"]) and TextureCombine.stale("kit") == [],
        TextureCombine.stale("kit"),
    )
    image("red.png", (255, 0, 0))

    # ---- a source map gone from disk ---------------------------------------
    reset()
    a1, a2, b = scene()
    path = combine([a1, a2, b])["maps"]["baseColor"]
    shown = sample(path, loop_uvs(b).mean(0))
    held, packed = open(path, "rb").read(), loop_uvs(b)
    os.remove(blue)
    refused = attempt(lambda: TextureCombine(log_level="ERROR").update("kit"))
    check(
        "an update is refused before any change where a source map is not on disk",
        str(refused) == "matB reads blue.png, not on disk"
        and open(path, "rb").read() == held
        and np.array_equal(loop_uvs(b), packed),
        refused,
    )
    again = attempt(lambda: TextureCombine(log_level="ERROR").recombine("kit"))
    check(
        "a re-combine leaves its part of the picture and names it",
        again["left"] == ["matB reads blue.png, not on disk"]
        and np.allclose(sample(again["maps"]["baseColor"], loop_uvs(b).mean(0)), shown, atol=2),
        again,
    )
    image("blue.png", (0, 0, 255))

    # ---- what the files do not hold, and what else reads them ---------------
    reset()
    a1, a2, b = scene()
    nodes = bpy.data.materials["matB"].node_tree
    shown = next(n for n in nodes.nodes if n.type == "TEX_IMAGE")
    mapping = nodes.nodes.new("ShaderNodeMapping")
    at = nodes.nodes.new("ShaderNodeTexCoord")
    nodes.links.new(at.outputs["UV"], mapping.inputs["Vector"])
    nodes.links.new(mapping.outputs["Vector"], shown.inputs["Vector"])
    mapping.inputs["Scale"].default_value = (3, 3, 1)
    packed = loop_uvs(b)
    refused = attempt(lambda: combine([a1, a2, b]))
    mapping.inputs["Scale"].default_value = (1, 1, 1)
    shown.image.pixels[0] = shown.image.pixels[0]
    dirty = attempt(lambda: combine([a1, a2, b])) if shown.image.is_dirty else None
    check(
        "a source tiled by a node, or painted on and not saved, is refused by name",
        (str(refused), str(dirty))
        == (
            "matB reads blue.png, tiled or moved by a node",
            "matB reads blue.png, painted on and not saved",
        )
        and np.array_equal(loop_uvs(b), packed),
        (refused, dirty),
    )
    shown.image.reload()
    spare = bpy.data.materials.new("spare")
    b.data.materials.append(spare)
    path = attempt(lambda: combine([a1, a2, b]))["maps"]["baseColor"]
    check(
        "a mapping that maps nothing is no tiling, and a slot no face wore stays",
        [m.name for m in b.data.materials] == ["spare", "kit"],
        [m.name for m in b.data.materials],
    )
    image_of = next(i for i in bpy.data.images if os.path.basename(i.filepath) == "kit_BaseColor.png")
    image_of.pixels[0] = 0.5
    refused = [attempt(lambda: getattr(TextureCombine(log_level="ERROR"), act)("kit")) for act in ("update", "recombine")]
    check(
        "a painting on the atlas that is not saved is not lost",
        {str(r) for r in refused} == {"kit_BaseColor.png: painted on and not saved -- save it first"},
        refused,
    )
    image_of.reload()
    held = open(path, "rb").read()
    group = bpy.data.node_groups.new("grp", "ShaderNodeTree")
    group.nodes.new("ShaderNodeTexImage").image = image_of
    made = attempt(lambda: TextureCombine(log_level="ERROR").update("kit", padding=9))
    check(
        "an atlas a node group reads is not painted over",
        made["maps"]["baseColor"] != path and open(path, "rb").read() == held,
        made,
    )
    made = attempt(lambda: TextureCombine(log_level="ERROR").update("kit", padding=5))
    bpy.data.node_groups.remove(group)

    # ---- worn by what no object's faces show --------------------------------
    for after in ("an update", "the next combine after a restore"):
        reset()
        a1, a2, b = scene()
        path = combine([a1, a2, b])["maps"]["baseColor"]
        kit = bpy.data.materials["kit"]
        group = bpy.data.node_groups.new("scatter", "GeometryNodeTree")
        node = group.nodes.new("GeometryNodeSetMaterial")
        node.inputs["Material"].default_value = kit
        spare = a1.data.copy()
        spare.use_fake_user = True
        held = open(path, "rb").read()
        if after == "an update":
            done = attempt(lambda: TextureCombine(log_level="ERROR").update("kit", padding=9))
        else:
            TextureCombine().restore("kit")
            done = attempt(lambda: combine([a1, a2, b], padding=9))
        check(
            f"{after} keeps a material that a node or a mesh without an object wears",
            node.inputs["Material"].default_value == kit
            and [m for m in spare.materials] == [kit]
            and open(path, "rb").read() == held
            and (
                worn(b) == {done["material"]} != {"kit"}
                if after == "an update"
                else "a combine named 'kit' exists" in str(done) and worn(b) == {"matB"}
            ),
            (done, node.inputs["Material"].default_value, list(spare.materials), worn(b)),
        )
        bpy.data.node_groups.remove(group)
        bpy.data.meshes.remove(spare)

    # ---- a leftover the person keeps ----------------------------------------
    reset()
    a1, a2, b = scene()
    path = combine([a1, a2, b])["maps"]["baseColor"]
    TextureCombine().restore("kit")
    kit = bpy.data.materials["kit"]
    kit.use_fake_user, kit.roughness = True, 0.93
    held = open(path, "rb").read()
    done = attempt(lambda: combine([a1, a2, b], padding=9))
    check(
        "a leftover with a fake user is written beside",
        bpy.data.materials.get("kit") == kit
        and abs(kit.roughness - 0.93) < 1e-5
        and open(path, "rb").read() == held
        and worn(b) == {done["material"]} != {"kit"},
        (done, worn(b)),
    )

    # ---- an update that fails once its material is made ---------------------
    reset()
    a1, a2, b = scene()
    combine([a1, a2, b])
    before, packed = TextureCombine.HOST.numbered(), loop_uvs(b)
    with mock.patch.object(type(TextureCombine.HOST), "save_records", side_effect=OSError("full")):
        failed = attempt(lambda: TextureCombine(log_level="ERROR").update("kit", padding=9))
    check(
        "an update that fails after its material leaves the set it was",
        isinstance(failed, OSError)
        and TextureCombine.HOST.numbered() == before
        and np.allclose(loop_uvs(b), packed, atol=1e-6)
        and [worn(o) for o in (a1, a2, b)] == [{"kit"}] * 3,
        (failed, TextureCombine.HOST.numbered(), before),
    )
    attempt(lambda: TextureCombine(log_level="ERROR").update("kit", padding=9))
    check(
        "the material an update replaced is deleted once it is done",
        [m.name for m in bpy.data.materials if m.name.startswith("kit")] == ["kit"]
        and attempt(lambda: TextureCombine(log_level="ERROR").restore("kit")) == ["A1", "A2", "B"],
        [m.name for m in bpy.data.materials],
    )

    # ---- override rows -----------------------------------------------------
    reset()
    a1, _, b = scene()
    combine([a1, b], rows=[{"kind": "material", "target": "matB", "scale": 0.5}])
    check(
        "a material row scales that material",
        abs(span(b) / span(a1) - 0.5) < 0.02,
        f"{span(b) / span(a1):.3f}",
    )

    reset()
    a1, _, b = scene()
    rows = [{"kind": "faces", "target": TextureCombine._face_ranges("B", [0])}]
    rows[0]["scale"] = 0.5
    combine([a1, b], rows=rows)
    check(
        "a faces row (<object>.f[a:b]) scales the islands under it",
        rows[0]["target"] == ["B.f[0:0]"] and abs(span(b) / span(a1) - 0.5) < 0.02,
        f"{rows[0]['target']} {span(b) / span(a1):.3f}",
    )

    reset()
    a1 = plane("A1", 0)
    a2 = plane("A2", 2, uv_scale=0.5)  # half the texels, same surface
    b = plane("B", 4)
    wear([a1, a2], material("matA", red))
    wear([b], material("matB", blue))
    combine([a1, a2, b], sizing="proportional")
    check(
        "proportional keeps a material's own ratios",
        abs(span(a2) / span(a1) - 0.5) < 0.02,
        f"{span(a2) / span(a1):.3f}",
    )

    # ---- linked duplicates -------------------------------------------------
    reset()
    a1, _, b = scene()
    inst = a1.copy()  # shares a1's mesh
    inst.name = "A1_inst"
    bpy.context.collection.objects.link(inst)
    combine([a1, b])  # the duplicate is not picked
    check(
        "every linked duplicate receives the material",
        worn(inst) == worn(a1) == worn(b) == {"kit"},
        [worn(o) for o in (a1, inst, b)],
    )
    check(
        "members lists the linked duplicate",
        "A1_inst" in TextureCombine.members("kit"),
        TextureCombine.members("kit"),
    )

    # ---- collisions refuse -------------------------------------------------
    reset()
    a1, a2, b = scene()
    combine([a1, b])
    check("a taken name refuses", raises(lambda: combine([a2], name="kit")))
    check(
        "a mesh in another combine refuses",
        raises(lambda: combine([a1, a2], name="other")),
    )

    # ---- update re-packs with new settings --------------------------------
    reset()
    a1, _, b = scene()
    combine([a1, b])
    combined = loop_uvs(b)
    bpy.ops.ed.undo_push(message="combined")
    TextureCombine(log_level="WARNING").update(
        "kit", rows=[{"kind": "material", "target": "matB", "scale": 0.5}]
    )
    check(
        "update keeps the name and applies the new rows",
        TextureCombine.names() == ["kit"] and abs(span(b) / span(a1) - 0.5) < 0.02,
        f"{TextureCombine.names()} {span(b) / span(a1):.3f}",
    )
    # Restore + re-combine are ONE step: one undo returns the combine as it
    # was, not the restored originals (references go stale across an undo).
    bpy.ops.ed.undo()
    b = bpy.data.objects["B"]
    check(
        "one undo takes an update back to the combine it replaced",
        TextureCombine.names() == ["kit"]
        and np.allclose(loop_uvs(b), combined, atol=1e-6),
        TextureCombine.names(),
    )
    tc = TextureCombine(log_level="ERROR")
    # No undo takes back a file: the update's maps are there.
    maps = tc.recombine("kit")["maps"]["baseColor"]
    drawn = [sample(maps, loop_uvs(bpy.data.objects[n]).mean(0)) for n in ("A1", "B")]
    check(
        "and a re-combine then writes the maps of that layout again",
        drawn[0][0] > 200 and drawn[1][2] > 200 and np.allclose(loop_uvs(b), combined, atol=1e-6),
        drawn,
    )

    # ---- a combine whose meshes are gone: refused, never forgotten --------
    reset()
    a1, _, b = scene()
    combine([a1, b])
    for o in (a1, b):
        bpy.data.objects.remove(o, do_unlink=True)
    check(
        "an update with no mesh left refuses and keeps the record",
        raises(lambda: TextureCombine(log_level="ERROR").update("kit"))
        and TextureCombine.names() == ["kit"],
        TextureCombine.names(),
    )

    # ---- what the rest is made with -------------------------------------------
    def pair():
        """A plane in matA and a strip in matB, each material worn by it alone."""
        a, q = plane("A", 0), strip("Q", [material("matB", blue)])
        wear([a], material("matA", red))
        return a, q

    def reopen():
        """Save the file and open it again: what has no user is gone."""
        path = os.path.join(tmp, "reopened.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)

    def linked(o, name):
        """A linked duplicate of *o*: another object that shows its mesh."""
        copy = o.copy()
        copy.name = name
        bpy.context.collection.objects.link(copy)
        return copy

    def slots(o):
        return [(s.link, s.material and s.material.name) for s in o.material_slots]

    def state(*names):
        """Per object, what a restore must give back."""
        return {
            n: (loop_uvs(bpy.data.objects[n]).tolist(), slots(bpy.data.objects[n]))
            for n in names
        }

    def shared():
        """A plane in matA, a strip in both, and a linked duplicate of that."""
        a, q = pair()
        bpy.data.objects.remove(q, do_unlink=True)
        bpy.data.meshes.remove(bpy.data.meshes["Q"])
        mats = [bpy.data.materials[m] for m in ("matA", "matB")]
        linked(strip("Q", mats, (0, 1, 1)), "Q2")
        return ("A", "Q", "Q2")

    def moved_maps(mat):
        """*mat* renamed, its maps moved to another folder."""
        mat.name = "tools"
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                path = image("moved.png", (9, 9, 9))
                node.image = bpy.data.images.load(path)

    def exchange(a, b):
        """Exchange the names of two objects, or of two meshes."""
        first, second = a.name, b.name
        a.name = "exchanging"
        b.name = first
        a.name = second

    def close(now, then):
        """Whether two :func:`state`\\ s agree, their UVs to a rounding."""
        return sorted(now) == sorted(then) and all(
            now[n][1] == then[n][1] and np.allclose(now[n][0], then[n][0], atol=2e-6) for n in now
        )

    def bmesh_edit(o, edit):
        import bmesh

        bm = bmesh.new()
        bm.from_mesh(o.data)
        edit(bmesh.ops, bm)
        bm.to_mesh(o.data)
        bm.free()

    def select_only(*objects):
        for o in bpy.data.objects:
            o.select_set(o in objects)
        bpy.context.view_layer.objects.active = objects[0]

    def own_blue():
        """A strip in matA, and a linked duplicate that holds matB itself."""
        p = strip("P", [material("matA", red)])
        own = linked(p, "Own")
        own.material_slots[0].link = "OBJECT"
        own.material_slots[0].material = material("matB", blue)
        return p, own

    tc = TextureCombine(log_level="ERROR")

    # ---- the law: no face shows anything else after a restore ----------------
    CHANNELS = ("baseColor", "roughness", "metallic", "emission", "normal")
    NEAR = 24  # of 255, on each spot of a face

    def pattern(name, channel, size=256):
        """A smooth picture unlike any other, whose every spot tells where it is."""
        path = os.path.join(tmp, f"{name}_{ptk.UvTransfer.CHANNEL_TOKENS[channel]}.png")
        rng = np.random.default_rng(zlib.crc32(os.path.basename(path).encode()))
        v, u = np.mgrid[0:size, 0:size] / size * 2 * np.pi
        phase, base = rng.uniform(0, 6, 3), rng.uniform(90, 165, 3)
        waves = zip(((1, 0), (0, 1), (1, 2)), phase)
        wave = np.stack([np.sin(u * a + v * b + p) for (a, b), p in waves], -1)
        if channel == "normal":
            wave = np.dstack([wave[..., :2] * 0.4, np.ones((size, size))])
            shown = 127.5 + 127.5 * wave / np.linalg.norm(wave, axis=2, keepdims=True)
        elif channel in ("roughness", "metallic"):
            shown = 128 + 80 * wave[..., :1].repeat(3, 2)
        else:
            shown = base + 80 * wave
        Image.fromarray(np.clip(shown, 0, 255).astype(np.uint8)).save(path)
        return path.replace("\\", "/")

    def zoo():
        """Meshes of three materials: turned, overlapping, folded onto itself, face by
        face, a linked duplicate in another, closed ones."""
        mats = []
        for name in ("matA", "matB", "matC"):
            mats.append(bpy.data.materials.new(name))
            btk.MatUtils.get_node_tree(mats[-1], create=True)
            maps = {channel: pattern(name, channel) for channel in CHANNELS}
            btk.MatManifest.restore(name, {"materials": {name: maps}})
        rng = np.random.default_rng(5)
        for name, n, side, at, turn, index in (
            ("plain", 4, 0.3, (0.05, 0.05), 0, [0]),
            ("turned", 4, 0.3, (0.2, 0.15), 20, [0]),
            ("many", 5, 0.35, (0.1, 0.6), 0, rng.integers(0, 3, 25)),
            ("folded", 4, 0.3, (0.5, 0.1), 0, [1, 1, 2, 2] * 4),
        ):
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=n, y_subdivisions=n, size=1)
            o = bpy.context.active_object
            o.name = o.data.name = name
            o.location = (3 * rng.random(), 3 * rng.random(), 0)
            uvs, a = loop_uvs(o) * side, np.radians(turn)
            uvs = uvs @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) + at
            if name == "folded":
                uvs[:, 0] = 0.65 - np.abs(uvs[:, 0] - 0.65)
            set_loop_uvs(o, uvs)
            for mat in mats:
                o.data.materials.append(mat)
            index = np.resize(index, len(o.data.polygons)).astype(np.int32)
            o.data.polygons.foreach_set("material_index", index)
        look = linked(bpy.data.objects["many"], "look")
        for slot in look.material_slots:
            slot.link = "OBJECT"
            slot.material = mats[2]
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = bpy.context.active_object.data.name = "cube"
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10)
        bpy.context.active_object.name = bpy.context.active_object.data.name = "ball"
        wear([bpy.data.objects["cube"]], mats[2])
        wear([bpy.data.objects["ball"]], mats[0])
        return ["plain", "turned", "many", "folded", "cube", "ball"]

    @functools.lru_cache(maxsize=32)
    def pixels(path, _written):
        return np.asarray(Image.open(path).convert("RGB"))

    def look_at(path, uvs):
        """The picture at *path* read at *uvs*, bilinear, repeating."""
        shown = pixels(path, os.stat(path).st_mtime_ns)
        h, w = shown.shape[:2]
        at = np.stack([uvs[..., 0] * w - 0.5, (1 - uvs[..., 1]) * h - 0.5], -1)
        low = np.floor(at).astype(int)
        part, out = at - low, 0.0
        for dx in (0, 1):
            for dy in (0, 1):
                weight = np.abs(1 - dx - part[..., 0]) * np.abs(1 - dy - part[..., 1])
                out = out + weight[..., None] * shown[(low[..., 1] + dy) % h, (low[..., 0] + dx) % w]
        return out

    def faces_show(o):
        """``(faces, spots, channels, 3)``: what each face of *o* shows at spots of its
        largest triangle, a normal map's as the direction on the mesh it stands for; nan
        where its material has no picture."""
        read = TextureCombine.HOST.read_mesh(o)
        uvs = read["uvs"][np.asarray(read["uv_ids"])[read["tri_corners"]]]
        verts = np.array([lp.vertex_index for lp in o.data.loops])[read["tri_corners"]]
        at = np.array([v.co for v in o.data.vertices])[verts]
        order = np.argsort(np.asarray(read["tri_area"]), kind="stable")
        largest = np.zeros(len(read["face_material"]), dtype=int)
        largest[read["tri_face"][order]] = order
        spots = np.array([(1, 1, 1), (3, 1, 1), (1, 3, 1), (1, 1, 3)]) / np.array([[3], [5], [5], [5]])
        out = np.full((len(largest), len(spots), len(CHANNELS), 3), np.nan)
        for i, name in enumerate(read["materials"]):
            on = np.flatnonzero(np.asarray(read["face_material"]) == i)
            maps = TextureTransfer.material_maps(TextureTransfer._material(name))
            where = np.einsum("sc,tcx->tsx", spots, uvs[largest[on]])
            for c, channel in enumerate(CHANNELS):
                if channel not in maps or not len(on):
                    continue
                shown = look_at(maps[channel], where)
                if channel == "normal":
                    edge, step = (np.diff(a[largest[on]], axis=1) for a in (at, uvs))
                    axes = np.linalg.pinv(step) @ edge  # where U and V go on the surface
                    axes /= np.linalg.norm(axes, axis=2, keepdims=True) + 1e-12
                    shown = np.einsum("tsk,tkx->tsx", shown[..., :2] - 127.5, axes)
                out[on, :, c] = shown
        return out

    def law(act):
        """*act* done: ``{object: the worst change by channel}`` of those a face of which
        shows something else after it."""
        meshes = [o.name for o in bpy.data.objects if o.type == "MESH"]
        before = {n: faces_show(bpy.data.objects[n]) for n in meshes}
        act()
        broken = {}
        for name, was in before.items():
            now = faces_show(bpy.data.objects[name])
            off = np.nan_to_num(np.abs(now - was)).max(axis=(0, 1, 3)) if len(now) else np.zeros(5)
            if not np.array_equal(np.isnan(now), np.isnan(was)) or off.max() >= NEAR:
                broken[name] = dict(zip(CHANNELS, off.round().tolist()))
        return broken

    def still_shown():
        """The objects a face of which wears no material of the sources yet."""
        return {
            o.name
            for o in bpy.data.objects
            for m in worn(o)
            if not m.startswith("mat")
        }

    reset()
    names = zoo()
    meshes = [*names, "look"]
    before = {n: (loop_uvs(bpy.data.objects[n]), slots(bpy.data.objects[n])) for n in meshes}
    result = {}
    options = dict(map_size=1024, padding=4, supersample=2)
    acts = {"combine": lambda: result.update(combine(names, **options))}
    acts.update({act: lambda act=act: getattr(tc, act)("kit") for act in ("recombine", "update", "restore")})
    broken = {act: law(run) for act, run in acts.items()}
    check(
        "a combine, a re-combine, an update and a restore change no face, on any channel",
        not any(broken.values()) and len(result["results"]) > 1 and set(result["maps"]) == set(CHANNELS),
        broken,
    )
    after = {n: (loop_uvs(bpy.data.objects[n]), slots(bpy.data.objects[n])) for n in meshes}
    check(
        "and each mesh has its UVs and its slots back",
        TextureCombine.names() == []
        and all(np.allclose(after[n][0], before[n][0], atol=1e-5) for n in meshes)
        and all({m for _l, m in after[n][1]} == {m for _l, m in before[n][1]} for n in meshes),
        [(n, before[n][1], after[n][1]) for n in meshes if before[n][1] != after[n][1]],
    )

    # What is done to a mesh since, and whether every face goes back after it.
    CHANNELS = CHANNELS[::4]  # a color, and what turns with its island
    def ops(name, act, faces=None):
        """*act* on *faces* of the object *name* (every one by default) in Edit Mode."""
        with btk.CoreUtils.window_context_override():
            o = bpy.data.objects[name]
            select_only(o)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_mode(type="FACE")
            bpy.ops.mesh.select_all(action="SELECT" if faces is None else "DESELECT")
            if faces is not None:
                bpy.ops.object.mode_set(mode="OBJECT")
                for i in faces:
                    o.data.polygons[i].select = True
                bpy.ops.object.mode_set(mode="EDIT")
            act()
            bpy.ops.object.mode_set(mode="OBJECT")

    def modifier(name, kind, **options):
        with btk.CoreUtils.window_context_override():
            select_only(bpy.data.objects[name])
            made = bpy.data.objects[name].modifiers.new("m", kind)
            for option, value in options.items():
                setattr(made, option, value)
            bpy.ops.object.modifier_apply(modifier="m")

    def uvs_of(name, move):
        o = bpy.data.objects[name]
        set_loop_uvs(o, move(loop_uvs(o)))

    def filled():
        ops("ball", lambda: bpy.ops.mesh.delete(type="FACE"), range(30, 33))

        def fill():
            bpy.ops.mesh.select_mode(type="EDGE")
            bpy.ops.mesh.select_all(action="DESELECT")
            bpy.ops.mesh.select_non_manifold()
            bpy.ops.mesh.fill_holes(sides=8)

        ops("ball", fill)

    def join(*names):
        with btk.CoreUtils.window_context_override():
            select_only(*(bpy.data.objects[n] for n in names))
            bpy.ops.object.join()

    def renamed(**to):
        held = [(bpy.data.objects[name], new) for name, new in to.items()]
        for o, _new in held:
            o.name = o.data.name = "aside"
        for o, new in held:
            o.name = o.data.name = new

    def fbx():
        path = os.path.join(tmp, "home.fbx")
        with btk.CoreUtils.window_context_override():
            select_only(bpy.data.objects["ball"])
            bpy.ops.export_scene.fbx(filepath=path, use_selection=True)
            bpy.data.meshes.remove(bpy.data.objects["ball"].data)
            bpy.ops.import_scene.fbx(filepath=path)

    def through_maya():
        path = os.path.join(tmp, "home.ma").replace("\\", "/")
        MaStating.save(path)
        with btk.CoreUtils.window_context_override():
            bpy.ops.wm.read_factory_settings(use_empty=True)
        btk.MayaSceneImport().import_scene(path)

    def own_mesh(name):
        o = bpy.data.objects[name]
        o.data = o.data.copy()

    def half(name, mat):
        o = bpy.data.objects[name]
        o.data.materials.append(mat)
        for p in o.data.polygons:
            if p.index % 2:
                p.material_index = len(o.data.materials) - 1

    def loose():
        join("plain", "cube")
        ops("plain", lambda: bpy.ops.mesh.separate(type="LOOSE"))

    M, U = bpy.ops.mesh, bpy.ops.uv
    turn = np.array([[0, 1], [-1, 0]])
    #: ``{what: (how, whether every face goes back)}``: None where the mesh it is done to
    #: may be left, False where each may.
    EDITS = {
        "nothing": (lambda: None, True),
        "renamed": (lambda: renamed(ball="new_ball", cube="new_cube"), True),
        "names exchanged": (lambda: renamed(ball="cube", cube="ball"), True),
        "duplicated": (lambda: (linked(bpy.data.objects["ball"], "copy"), own_mesh("copy")), True),
        "a linked duplicate made single": (lambda: own_mesh("look"), True),
        "joined": (lambda: join("plain", "cube", "ball"), True),
        "joined and separated": (loose, True),
        "faces deleted": (lambda: ops("ball", lambda: M.delete(type="FACE"), range(20, 40)), True),
        "deleted and filled": (filled, None),
        "extruded": (
            lambda: ops(
                "ball",
                lambda: M.extrude_region_move(TRANSFORM_OT_translate={"value": (0, 0, 0.4)}),
                range(20, 40),
            ),
            None,
        ),
        "extruded each": (
            lambda: ops(
                "ball",
                lambda: M.extrude_faces_move(TRANSFORM_OT_shrink_fatten={"value": 0.1}),
                range(20, 40),
            ),
            None,
        ),
        "inset": (lambda: ops("ball", lambda: M.inset(thickness=0.02), range(20, 40)), None),
        "beveled": (lambda: modifier("cube", "BEVEL", width=0.1, segments=2), None),
        "vertices merged": (lambda: ops("ball", lambda: M.remove_doubles(threshold=0.18)), None),
        "decimated": (lambda: modifier("ball", "DECIMATE", ratio=0.5), None),
        "dissolved": (lambda: ops("ball", lambda: M.dissolve_limited(angle_limit=0.4)), None),
        "mirrored": (lambda: modifier("ball", "MIRROR"), None),
        "mirrored, U flipped": (lambda: modifier("ball", "MIRROR", use_mirror_u=True), None),
        "subdivided": (lambda: modifier("ball", "SUBSURF", levels=1), None),
        "solidified": (lambda: modifier("ball", "SOLIDIFY", thickness=0.1), None),
        "triangulated": (lambda: ops("ball", lambda: M.quads_convert_to_tris()), True),
        "flipped": (lambda: ops("ball", lambda: M.flip_normals()), True),
        "re-sorted": (lambda: ops("ball", lambda: M.sort_elements(type="REVERSE", elements={"FACE"})), True),
        "UVs moved": (lambda: uvs_of("ball", lambda uv: uv + 0.1), None),
        "UVs scaled": (lambda: uvs_of("ball", lambda uv: (uv - 0.5) * 0.9 + 0.5), None),
        "UVs turned": (lambda: uvs_of("ball", lambda uv: (uv - 0.5) @ turn + 0.5), None),
        "UVs flipped": (lambda: uvs_of("ball", lambda uv: uv * (1, -1) + (0, 1)), None),
        "UVs moved by a tile": (lambda: uvs_of("ball", lambda uv: uv + (1, -2)), True),
        "packed": (lambda: ops("ball", lambda: U.pack_islands(margin=0.01)), None),
        "projected": (lambda: ops("ball", lambda: U.smart_project(island_margin=0.01)), None),
        "projected from a cube": (lambda: ops("ball", lambda: U.cube_project(cube_size=2)), None),
        "unwrapped": (lambda: ops("ball", lambda: U.unwrap(margin=0.01)), None),
        "laid out for a lightmap": (
            lambda: ops("ball", lambda: U.lightmap_pack(PREF_CONTEXT="ALL_FACES")),
            None,
        ),
        "home from an FBX": (fbx, True),
        # Which holds no material that nothing wears: the sources are gone.
        "through a Maya scene": (through_maya, False),
        "material duplicated": (
            lambda: wear([bpy.data.objects["ball"]], bpy.data.objects["ball"].active_material.copy()),
            True,
        ),
        "half of it in a source": (lambda: half("ball", bpy.data.materials["matB"]), None),
    }

    reset()
    # A folder of its own: a file no run wrote over tells its layout without a number,
    # which the add-on's own FBX export drops.
    law_dir = os.path.join(tmp, "law")
    combine(zoo(), map_size=1024, padding=4, output_dir=law_dir)
    combined = os.path.join(tmp, "combined.blend")
    bpy.ops.wm.save_as_mainfile(filepath=combined)
    pictures = {p: p.read_bytes() for p in Path(law_dir).glob("*.png")}
    for what, (edit, whole) in EDITS.items():
        for act in ("restore", "update") if what in ("nothing", "UVs moved", "subdivided", "joined") else ("restore",):
            for file, held in pictures.items():
                file.write_bytes(held)
            bpy.ops.wm.open_mainfile(filepath=combined)
            broken, left, tag = None, None, what if act == "restore" else f"{what}, then updated"
            try:
                edit()
                broken = law(lambda: tc.update("kit")) if act == "update" else {}
                broken = {**broken, **law(lambda: tc.restore("kit"))}
                left = still_shown()
            except Exception:  # noqa: BLE001 -- the check's detail
                broken = traceback.format_exc()
            good = broken == {} and bool(left) == (TextureCombine.names() == ["kit"])
            if whole:
                good = good and left == set()
            elif whole is None:
                good = good and not (left or set()) & {"plain", "turned", "many", "look", "folded"}
            check(f"no face shows anything else after a restore: {tag}", good, (broken, left))
    # Edits and acts at random, in any order.
    def edit_any(rng):
        """One edit of one mesh, or two, picked at random: what it was."""
        shown = sorted(o.name for o in bpy.data.objects if o.type == "MESH")
        name, other = rng.choice(shown), rng.choice(shown)
        o = bpy.data.objects[name]
        faces = len(o.data.polygons)
        some = range(1 + rng.randrange(faces), faces)  # one is left
        mats = [bpy.data.materials[m] for m in ("matA", "matB", "matC") if m in bpy.data.materials]

        def source():
            o.data.materials.append(rng.choice(mats))
            for i in some:
                o.data.polygons[i].material_index = len(o.data.materials) - 1

        edits = {
            "duplicated": lambda: (linked(o, "copy"), setattr(o, "data", o.data.copy())),
            "linked": lambda: linked(o, "twin"),
            "renamed": lambda: setattr(o, "name", f"renamed{rng.randrange(99)}"),
            "deleted": lambda: len(shown) > 4 and bpy.data.objects.remove(o),
            "moved": lambda: uvs_of(name, lambda uv: uv + 0.1),
            "by a tile": lambda: uvs_of(name, lambda uv: uv + (1, -2)),
            "in a source": source,
        }
        if o.data.users == 1:
            edits.update(
                {
                    "faces deleted": lambda: faces > 4 and ops(name, lambda: M.delete(type="FACE"), some),
                    "subdivided": lambda: faces < 300 and modifier(name, "SUBSURF", levels=1),
                    "triangulated": lambda: ops(name, lambda: M.quads_convert_to_tris()),
                    "inset": lambda: ops(name, lambda: M.inset(thickness=0.02), some),
                    "mirrored": lambda: faces < 300 and modifier(name, "MIRROR"),
                }
            )
            if other != name and bpy.data.objects[other].data.users == 1:
                edits["joined"] = lambda: join(name, other)
        what = rng.choice(sorted(edits))
        edits[what]()
        return f"{what}: {name}"

    def unless_refused(act):
        try:
            act()
        except ValueError:  # nothing of the set is left to take
            pass

    for seed in range(2):
        for file, held in pictures.items():
            file.write_bytes(held)
        bpy.ops.wm.open_mainfile(filepath=combined)
        rng, done, broken = random.Random(seed), [], {}
        for act in [*rng.choices(("update", "recombine", "restore"), k=4), "restore"]:
            try:
                done += [edit_any(rng), edit_any(rng), act]
                if TextureCombine.names():
                    broken = law(lambda: unless_refused(lambda: getattr(tc, act)("kit")))
            except Exception:  # noqa: BLE001 -- the check's detail
                broken = traceback.format_exc()
            if broken:
                break
        check(f"no act changes what a face shows, whatever was done: walk {seed}", not broken, (done, broken))

    # ---- what a combine leaves on the scene, and what it reads back -----------
    reset()
    names = shared()
    before = state(*names)
    held = {n: sorted(bpy.data.objects[n].data.keys()) for n in names}
    combine(names)
    [layout] = TextureCombine.HOST.load_records()[0]["layouts"]
    numbers = TextureCombine.HOST.numbered()
    moved_maps(bpy.data.materials["kit"])
    owner, said = TextureCombine.owner(["Q2"]), tc.skipped("kit")
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "the layout is written on the material, nothing on a mesh, and found whatever it is called",
        numbers == {"kit": f"{layout['number']}.0"}
        and {n: sorted(bpy.data.objects[n].data.keys()) for n in names} == held
        and (owner, said) == ("kit", [])
        and close(state(*names), before),
        (numbers, owner, said, restored),
    )

    reset()
    a, q = pair()
    b = plane("B", 2)
    wear([b], bpy.data.materials["matB"])
    combine([a, q, b])
    TextureTransfer(log_level="ERROR").transfer([a], [b], assign=True, output_dir=out_dir, size=16)
    check(
        "a copy of what shows a layout shows none once it is another run's result",
        set(TextureCombine.HOST.numbered()) == {"kit"} and worn(a) != {"kit"},
        (TextureCombine.HOST.numbered(), worn(a)),
    )

    reset()
    a, q = pair()
    before = state("A", "Q")
    combine([a, q])
    uvs = loop_uvs(q)
    was, uvs[0] = uvs[0].copy(), loop_uvs(a).mean(axis=0)  # a corner pulled over another's
    set_loop_uvs(q, uvs)
    held, said = state("Q"), attempt(lambda: tc.skipped("kit"))
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "a mesh whose UVs no combine gave it is left whole, and why is said",
        said == ["Q: 3 of its faces lie on no one piece of the combine (unwrapped, packed or joined since)"]
        and restored == ["A"]
        and state("Q") == held
        and TextureCombine.names() == ["kit"]
        and bpy.data.materials["matB"].use_fake_user,
        (said, restored),
    )
    refused = attempt(lambda: tc.update("kit"))
    check(
        "an update of no other says the same",
        isinstance(refused, ValueError)
        and str(refused) == f"kit: none of its meshes can be updated: {said[0]}",
        refused,
    )
    uvs[0] = was
    set_loop_uvs(q, uvs)
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "and it goes back once they are the combine's again",
        restored == ["Q"]
        and close(state("A", "Q"), before)
        and TextureCombine.names() == []
        and not bpy.data.materials["matB"].use_fake_user,
        restored,
    )

    reset()
    a, q = pair()
    combine([a, q])
    wear([q], material("gold", blue))
    held = state("Q")
    done = [tc.skipped("kit"), TextureCombine.members("kit"), attempt(lambda: tc.restore("kit"))]
    check(
        "a mesh given another material is the combine's no more",
        done == [[], ["A"], ["A"]] and state("Q") == held and TextureCombine.names() == [],
        done,
    )

    # ---- in the recorded UV map, whichever is read by then ----------------
    reset()
    a, q = pair()
    before = state("A", "Q")
    combine([a, q])
    layers = q.data.uv_layers
    layers.new(name="Mirror")
    set_loop_uvs(q, np.full((len(q.data.loops), 2), 0.25), "Mirror")
    layers.active, layers["Mirror"].active_render = layers["Mirror"], True
    layout = loop_uvs(q)
    tc.recombine("kit")
    recombined = np.array_equal(loop_uvs(q), layout)
    tc.update("kit", map_size=128)
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "a restore writes into the UV map combined, not the one read now",
        recombined
        and close(state("A", "Q"), before)
        and (loop_uvs(q, "Mirror") == 0.25).all(),
        (recombined, restored),
    )

    reset()
    a, q = pair()
    before = state("Q")["Q"][0]
    combine([a, q])
    q.data.uv_layers["UVMap"].name = "Packed"
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "a UV map renamed since is the one restored",
        restored == ["A", "Q"] and np.allclose(loop_uvs(q, "Packed"), before, atol=1e-6),
        restored,
    )

    # ---- one linked mesh made two (Make Single User) ----------------------
    for name in ("Q", "Q2"):  # either may keep the datablock recorded
        reset()
        names = shared()
        before = state(*names)
        combine(names)
        o = bpy.data.objects[name]
        o.data = o.data.copy()
        owner, members = TextureCombine.owner([name]), sorted(TextureCombine.members("kit"))
        updated = attempt(lambda: tc.update("kit", map_size=128))
        drawn = [colors(bpy.data.objects[n]) for n in ("Q", "Q2")]
        restored = attempt(lambda: tc.restore("kit"))
        check(
            f"{name} made single is a member still, updated and restored",
            owner == "kit"
            and members == list(names)
            and drawn == ["rbb", "rbb"]
            and close(state(*names), before)
            and TextureCombine.names() == [],
            (owner, members, drawn, restored, updated),
        )

    # ---- the source materials, over a save ---------------------------------
    reset()
    library = os.path.join(tmp, "wood.blend").replace("\\", "/")
    bpy.data.libraries.write(library, {material("Wood", red)}, fake_user=True)

    def link_wood():
        with bpy.data.libraries.load(library, link=True) as (_, wanted):
            wanted.materials = ["Wood"]
        return wanted.materials[0]

    reset()
    a, q = strip("A", [link_wood()]), strip("Q", [material("matB", blue)])
    before = loop_uvs(a)
    combine([a, q])
    reopen()  # a fake user on a linked material is not saved, nor the material
    packed = loop_uvs(bpy.data.objects["A"])
    said = attempt(lambda: tc.skipped("kit"))
    restored = attempt(lambda: tc.restore("kit"))
    a = bpy.data.objects["A"]
    check(
        "a mesh whose linked material a save let go is left whole, and said",
        said
        == [
            "A: 3 of its faces show Wood [wood.blend], which is gone from the scene,"
            " or reads other maps now"
        ]
        and restored == ["Q"]
        and worn(a) == {"kit"}
        and np.array_equal(loop_uvs(a), packed),
        (said, restored, worn(a), TextureCombine.names()),
    )
    link_wood()
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "and restored once it is linked again",
        restored == ["A"]
        and full_names(a) == ["Wood [wood.blend]"] * 3
        and np.allclose(loop_uvs(a), before, atol=1e-7),
        (restored, [m and m.name_full for m in wearing(a)]),
    )

    reset()  # an island is its dominant material's; Q's first face wears another
    q = strip("Q", [material("matA", red), material("matB", blue)], (0, 1, 1))
    combine([q])
    reopen()
    restored = attempt(lambda: tc.restore("kit"))
    q = bpy.data.objects["Q"]
    check(
        "a material that covers the lesser part of an island outlives a save",
        restored == ["Q"] and full_names(q) == ["matA", "matB", "matB"],
        (restored, sorted(worn(q))),
    )

    # ---- slots an object holds itself --------------------------------------
    reset()  # a linked duplicate in a material of its own, and one without
    p = strip("P", [material("matA", red)])
    own, same = p.copy(), p.copy()
    for o, name in ((own, "Own"), (same, "Same")):
        o.name = name
        bpy.context.collection.objects.link(o)
    own.material_slots[0].link = "OBJECT"
    own.material_slots[0].material = material("matB", blue)
    trio = [p, own, same]
    before, held = loop_uvs(p), [slots(o) for o in trio]
    result = combine([p])
    drawn = [colors(o) for o in trio]
    check(
        "a linked duplicate that holds its own material gets its own result",
        drawn == ["rrr", "bbb", "rrr"] and len(result["results"]) == 2,
        (drawn, [slots(o) for o in trio]),
    )
    attempt(lambda: tc.recombine("kit"))
    check(
        "a re-combine reads each through its own",
        [colors(o) for o in trio] == drawn,
        [slots(o) for o in trio],
    )
    reopen()
    restored = attempt(lambda: tc.restore("kit"))
    trio = [bpy.data.objects[n] for n in ("P", "Own", "Same")]
    check(
        "and a restore gives each back its own slots",
        restored == ["P", "Same", "Own"]
        and [slots(o) for o in trio] == held
        and np.allclose(loop_uvs(trio[0]), before, atol=1e-7),
        (restored, [slots(o) for o in trio]),
    )

    reset()
    p, own = own_blue()
    before = [slots(o) for o in (p, own)]
    combine([p])
    exchange(p, own)
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "objects that exchanged names each get their own materials back",
        [slots(o) for o in (p, own)] == before,
        (restored, [slots(o) for o in (p, own)]),
    )

    for act in ("restore", "update", "recombine"):
        reset()
        p, own = own_blue()
        combine([p])
        held = slots(p)
        own.material_slots[0].material = material("gold", blue)
        done = attempt(lambda: getattr(tc, act)("kit"))
        check(  # its UVs are the mesh's, which goes back whole or not at all
            f"a material an object was given since the combine outlives {act}",
            slots(own) == [("OBJECT", "gold")]
            and slots(p) == held
            and [why.split(" of ")[-1] for why in tc.skipped("kit")]
            == ["its faces are in one UV island with faces that wear another material"],
            (done, slots(own), slots(p), tc.skipped("kit")),
        )

    reset()
    p, own = own_blue()
    combine([p])
    own.material_slots[0].link = "DATA"  # it reads the mesh's slot from now on
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "a slot linked to the mesh since goes back as the mesh does, which it shows",
        slots(p) == slots(own) == [("DATA", "matA")],
        (restored, slots(p), slots(own)),
    )

    reset()  # hundreds of objects may show one dense mesh
    p, own = own_blue()
    for i in range(30):
        linked(p, f"P{i}")
    read, faces = TextureTransfer.face_materials, []

    def count(cls, o):
        faces.append(getattr(o, "name", None))
        return read(o)

    TextureTransfer.face_materials = classmethod(count)
    try:
        tc.gather([p])
        gathered = set(faces)
        combine([p])
        del faces[:]  # the transfer reads every object it writes for
        TextureCombine.owner(["P7"])
        tc.skipped("kit")
    finally:
        del TextureTransfer.face_materials  # its base holds the real one
    check(
        "the faces of a shared mesh are read once for all that wear alike",
        gathered == {"P", "Own"} and set(faces) <= {"P", "Own", "P7"},  # the one asked of
        (sorted(gathered), sorted(set(faces))),
    )

    reset()  # Preferences > Editing > Link Materials To: Object
    q = strip("Q", [None, None], (0, 1, 1))
    for slot, mat in zip(q.material_slots, (material("matA", red), material("matB", blue))):
        slot.link = "OBJECT"
        slot.material = mat
    held = slots(q)
    combine([q])
    drawn = worn(q), colors(q)
    tc.restore("kit")
    check(
        "a mesh whose object holds every slot is combined and restored",
        drawn == ({"kit"}, "rbb") and slots(q) == held and full_names(q) == ["matA", "matB", "matB"],
        (drawn, slots(q)),
    )

    reset()  # its corners lie a rounding apart, and a pack brings them together
    with btk.CoreUtils.window_context_override():
        bpy.ops.mesh.primitive_monkey_add()
        s = bpy.context.active_object
        s.name = s.data.name = "S"
        s.modifiers.new("Smooth", "SUBSURF").levels = 1
        bpy.ops.object.modifier_apply(modifier="Smooth")
    wear([s], material("matA", red))
    q = strip("Q", [material("matB", blue)])
    before = state("S", "Q")
    combine([s, q])
    done = [attempt(lambda: tc.recombine("kit")), attempt(lambda: tc.update("kit", map_size=128))]
    said, restored = tc.skipped("kit"), attempt(lambda: tc.restore("kit"))
    check(
        "a mesh with an applied subdivision is updated and restored",
        all(isinstance(each, dict) for each in done)
        and (said, restored) == ([], ["Q", "S"])
        and close(state("S", "Q"), before),
        (said, restored, [str(each)[:80] for each in done]),
    )

    # ---- undone, and saved between ------------------------------------------
    def undo_push():
        with btk.CoreUtils.window_context_override():
            bpy.ops.ed.undo_push(message="test")

    reset()
    before = state(*(o.name for o in pair()))
    undo_push()
    combine(["A", "Q"])
    made = TextureCombine.members("kit"), len(TextureCombine.HOST.numbered())
    bpy.ops.ed.undo()
    undone = TextureCombine.names(), TextureCombine.HOST.numbered(), state("A", "Q") == before
    bpy.ops.ed.redo()
    redone = TextureCombine.members("kit"), len(TextureCombine.HOST.numbered())
    check(
        "an undo of a combine takes the materials and the record back together",
        made == redone == (["A", "Q"], 1) and undone == ([], {}, True),
        (made, undone, redone),
    )
    reopen()
    undo_push()
    packed = state("A", "Q")
    first = attempt(lambda: tc.restore("kit"))
    gone = TextureCombine.names(), close(state("A", "Q"), before)
    bpy.ops.ed.undo()
    back = TextureCombine.names(), TextureCombine.members("kit"), state("A", "Q") == packed
    reopen()
    second = attempt(lambda: tc.restore("kit"))
    check(
        "an undo of a restore brings both back, and a save keeps them",
        gone == ([], True)
        and back == (["kit"], ["A", "Q"], True)
        and first == second == ["A", "Q"]
        and close(state("A", "Q"), before),
        (first, gone, back, second),
    )

    # ---- a run that fails ---------------------------------------------------
    transfer = ptk.UvTransfer.transfer_materials

    def full(*args, **options):
        transfer(*args, **options)  # its files are written by then
        raise OSError("the disk is full")

    for act in ("combine", "recombine", "update"):
        reset()
        a, q = pair()
        combine([a, q]) if act != "combine" else None
        held = {path: path.read_bytes() for path in Path(out_dir).glob("kit_*.png")}
        before, entries = state("A", "Q"), TextureCombine.HOST.load_records()
        ptk.UvTransfer.transfer_materials = full
        try:
            options = {"map_size": 128} if act == "update" else {}
            failed = attempt(
                lambda: combine([a, q]) if act == "combine" else getattr(tc, act)("kit", **options)
            )
        finally:
            ptk.UvTransfer.transfer_materials = transfer
        check(
            f"{act}: one that fails leaves the meshes, the record and the maps as they were",
            isinstance(failed, OSError)
            and state("A", "Q") == before
            and TextureCombine.HOST.load_records() == entries
            and all(path.read_bytes() == was for path, was in held.items()),
            failed,
        )

    reset()
    before = state(*(o.name for o in pair()))
    combine(["A", "Q"])
    tc.restore("kit", forget=False)
    refused = [attempt(lambda: getattr(tc, act)("kit")) for act in ("recombine", "update")]
    check(
        "a re-combine and an update of what nothing shows are refused",
        all(isinstance(each, ValueError) and "nothing shows it" in str(each) for each in refused)
        and close(state("A", "Q"), before)
        and TextureCombine.names() == ["kit"],
        refused,
    )

    # ---- a mesh that cannot be edited ----------------------------------------
    reset()
    library = os.path.join(tmp, "part.blend").replace("\\", "/")
    bpy.data.libraries.write(library, {strip("Part", [material("matP", red)]).data}, fake_user=True)
    reset()
    a, q = pair()
    with bpy.data.libraries.load(library, link=True) as (_, wanted):
        wanted.meshes = ["Part"]
    part = bpy.data.objects.new("Part", wanted.meshes[0])
    bpy.context.collection.objects.link(part)
    held = state("A", "Q", "Part")
    refused = attempt(lambda: combine([a, q, part]))
    check(
        "a linked mesh is refused before any other is changed",
        isinstance(refused, ValueError)
        and str(refused)
        == "Part: its mesh is linked from a library and cannot be edited; make it local to "
        "edit its UVs"
        and state("A", "Q", "Part") == held
        and TextureCombine.names() == []
        and TextureCombine.HOST.numbered() == {},
        refused,
    )

    # ---- the source materials, worn elsewhere too -----------------------------
    reset()
    a, q = pair()
    other = strip("Other", [bpy.data.materials["matB"]])  # in no combine
    bpy.data.materials["matA"].use_fake_user = True  # the person's
    combine([a, q])
    during = [bpy.data.materials[m].use_fake_user for m in ("matA", "matB")]
    bpy.data.objects.remove(other, do_unlink=True)
    for _ in range(2):
        reopen()
    restored = attempt(lambda: tc.restore("kit"))
    check(
        "a source worn elsewhere outlives that, and no fake user of the combine's is left",
        during == [True, True]
        and restored == ["A", "Q"]
        and worn(bpy.data.objects["Q"]) == {"matB"}
        and bpy.data.materials["matA"].use_fake_user
        and not bpy.data.materials["matB"].use_fake_user,
        (during, restored, [m.name for m in bpy.data.materials if m.use_fake_user]),
    )

    # ---- a record as released versions wrote it --------------------------------
    def encoded(values, kind):
        raw = np.ascontiguousarray(values, dtype=kind).tobytes()
        return base64.b64encode(zlib.compress(raw)).decode("ascii")

    def release(reads):
        """The record of the combine just made of *reads* as released versions wrote it:
        each mesh's originals by its datablock's name, nothing said on the material."""
        host = TextureCombine.HOST
        [entry] = host.load_records()
        [layout] = entry["layouts"]
        first, meshes = layout["pictures"][0], {}
        for name, read in reads.items():
            mesh, ids = bpy.data.objects[name].data, read["uv_ids"].astype(np.int32)
            counts = np.array([p.loop_total for p in mesh.polygons], dtype=np.int32)
            crc = zlib.crc32(ids.tobytes(), zlib.crc32(counts.tobytes()))
            meshes[mesh.name_full] = {
                "transforms": host.sharing(name),
                "uv_set": read["uv_set"],
                "fingerprint": [len(counts), len(read["uvs"]), crc],
                "uvs": encoded(read["uvs"], np.float32),
                "materials": read["materials"],
                "face_material": encoded(read["face_material"], np.int32),
            }
        old = {
            **{k: v for k, v in entry.items() if k not in ("id", "name", "layouts")},
            "schema": 1,
            "settings": {k: v for k, v in layout["settings"].items() if k != "uv_set"},
            "sources": {spec["name"]: spec for spec in layout["sources"]},
            "material": first["material"],
            "maps": first["maps"],
            "meshes": meshes,
        }
        host.save_records([])
        host.save_records({"kit": old}, released=True)
        for mat in host.numbered():
            del bpy.data.materials[mat][TextureTransfer.LAYOUT_STAMP]
        reopen()

    for act in ("restore", "update", "recombine"):
        reset()
        a, q = pair()
        linked(q, "Q2")
        before = state("A", "Q", "Q2")
        reads = {n: TextureCombine.HOST.read_mesh(n) for n in ("A", "Q")}
        combine([a, q], sizing="proportional")
        release(reads)
        exchange(bpy.data.objects["A"], bpy.data.objects["Q"])  # their datablocks tell them
        read = TextureCombine.names(), TextureCombine.owner(["Q2"]), tc.skipped("kit")
        done = attempt(lambda: getattr(tc, act)("kit"))
        drawn = colors(bpy.data.objects["Q2"])
        restored = attempt(lambda: tc.restore("kit")) if act != "restore" else done
        exchange(bpy.data.objects["A"], bpy.data.objects["Q"])
        check(
            f"a released record is read, and its meshes go back: {act}",
            read == (["kit"], "kit", [])
            and drawn == "bbb"
            and not isinstance(done, Exception)
            and close(state("A", "Q", "Q2"), before)
            and not TextureCombine.HOST.load_records(released=True),
            (read, drawn, done, restored),
        )

    reset()  # a mesh under a member's names, and a member under others
    a, q = pair()
    before = state("Q")
    reads = {n: TextureCombine.HOST.read_mesh(n) for n in ("A", "Q")}
    combine([a, q], sizing="proportional")
    release(reads)
    q = bpy.data.objects["Q"]
    q.name = q.data.name = "Hero"
    fresh = strip("Q", [bpy.data.materials["matB"]])  # its source, brought in again
    held, hero = state("Q"), state("Hero")
    owner = TextureCombine.owner(["Hero"]), TextureCombine.owner(["Q"])
    said, restored = tc.skipped("kit"), attempt(lambda: tc.restore("kit"))
    check(
        "a released set: a member under names of its own is left and named, and what took its "
        "names is not touched",
        owner == ("kit", None)
        and len(said) == 1
        and said[0].startswith("Hero: 3 of its faces are not found as an older version")
        and restored == ["A"]
        and (state("Q"), state("Hero")) == (held, hero)
        and TextureCombine.names() == ["kit"],
        (owner, said, restored),
    )

    # ---- a source its maps are gone from, and one that is gone itself ----------
    def given(mat):
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE":
                node.image = bpy.data.images.load(green)

    def taken(mat):
        bpy.data.materials.remove(mat)
        material("matB", green)

    green = image("green.png", (0, 255, 0))
    for act, expected in (
        (given, "matB reads other maps than it was combined from: painted from green.png."),
        (taken, "matB is another material, which took the name of the one combined: painted from green.png."),
    ):
        reset()
        combine(pair())
        reopen()
        act(bpy.data.materials["matB"])
        with mock.patch.object(tc.logger, "warning") as warned:
            tc.recombine("kit")
        said = [call.args[0] for call in warned.call_args_list]
        reopen()  # it is what the picture is painted from now: the file keeps it
        restored = attempt(lambda: tc.restore("kit"))
        check(
            f"a re-combine says what became of a source: {act.__name__}",
            said == [expected] and restored == ["A", "Q"] and colors(bpy.data.objects["Q"]) == "ggg",
            (said, restored),
        )

    # ---- a mesh of a save older than the updates -------------------------------
    reset()
    combine(pair())
    older = os.path.join(tmp, "older.blend")
    for path in (older, os.path.join(tmp, "newer.blend")):
        bpy.ops.wm.save_as_mainfile(filepath=path)
    for padding in (3, 4):  # another file wrote the older's map: beside it
        tc.update("kit", padding=padding)
    with bpy.data.libraries.load(older) as (_, wanted):
        wanted.objects = ["Q"]
    home = wanted.objects[0]
    bpy.context.collection.objects.link(home)
    held, worn_by = state(home.name), sorted(worn(home))
    expected = [f"{home.name} {TextureCombine.UNSURE.format(*worn_by)}"]
    said = [tc.skipped("kit"), tc.update("kit")["left"]]
    restored = attempt(lambda: tc.restore("kit"))
    said.append(tc.skipped("kit"))
    check(
        "a mesh of a save older than the updates is left as it is, and named",
        said == [expected] * 3 and restored == ["A", "Q"] and state(home.name) == held,
        (said, expected, restored),
    )

    # ---- two combines of one file -----------------------------------------
    for act in ("restore", "forget"):
        reset()
        a = strip("A", [material("matA", red)])
        combine([a])  # keeps matA alive, for itself so far
        q = strip("Q", [bpy.data.materials["matA"]])
        before = state("Q")
        combine([q], name="second")
        wear([a], material("matC", blue)) if act == "forget" else None
        getattr(tc, act)("kit")
        if act == "restore":
            bpy.data.objects.remove(bpy.data.objects["A"], do_unlink=True)
        for _ in range(2):  # the first save drops the mesh that held it
            reopen()
        restored = attempt(lambda: tc.restore("second"))
        check(
            f"a source another set needs outlives the first's {act}",
            restored == ["Q"]
            and close(state("Q"), before)
            and not bpy.data.materials["matA"].use_fake_user,
            (restored, [m.name for m in bpy.data.materials]),
        )

    reset()
    a, q = pair()
    combine([a, q])
    held, kit = loop_uvs(q), bpy.data.materials["kit"]
    tc.restore("kit")
    del kit[TextureTransfer.LAYOUT_STAMP]  # a material like any other from now on
    copy = strip("Copy", [kit])
    set_loop_uvs(copy, held)
    before, drawn = state("Copy"), colors(copy)
    combine([copy], name="second")  # its source is what the first painted
    [source] = TextureCombine.entry("second")["sources"]
    held = {path: Path(path).read_bytes() for path in source["maps"].values()}
    combine([a, q])
    kept = {path: Path(path).read_bytes() for path in held} == held
    drew = colors(q), colors(copy)
    reopen()
    restored = attempt(lambda: tc.restore("second"))
    copy = bpy.data.objects["Copy"]
    check(
        "a combine writes over no map another set restores to",
        kept
        and drew == ("bbb", "bbb")
        and restored == ["Copy"]
        and close(state("Copy"), before)
        and colors(copy) == drawn == "bbb",
        (kept, drew, restored, colors(copy), [m.name for m in bpy.data.materials]),
    )

    # ---- two materials of one name: a local and a linked one --------------
    reset()
    library = os.path.join(tmp, "paint.blend").replace("\\", "/")
    bpy.data.libraries.write(library, {material("Paint", blue)}, fake_user=True)
    reset()
    local = material("Paint", red)
    with bpy.data.libraries.load(library, link=True) as (_, wanted):
        wanted.materials = ["Paint"]
    q = strip("Q", [local, wanted.materials[0]], (0, 1, 0))
    before = full_names(q)
    combine([q])
    drawn = colors(q)
    tc.recombine("kit")
    check(
        "a combine and its re-combine read each of two materials of one name",
        len(set(before)) == 2 and drawn == colors(q) == "rbr",
        (before, drawn, colors(q)),
    )
    tc.restore("kit")
    check("and a restore gives each its faces", full_names(q) == before, full_names(q))

    # ---- stacked islands whose faces wear different materials -------------
    reset()
    mats = [material("matA", red), material("matB", blue)]
    q, t = strip("Q", mats, (0, 1, 1)), strip("T", mats[1:])
    copy = strip("Q2", mats, (0, 1, 1))
    result = combine([q, t, copy])
    check(
        "islands stacked with other materials pack apart, into one result",
        worn(q) == worn(t) == {"kit"}
        and [colors(o) for o in (q, t, copy)] == ["rbb", "bbb", "rbb"]
        and list(result.get("results") or {}) == ["kit"],
        ([worn(o) for o in (q, t)], [colors(o) for o in (q, t, copy)]),
    )
    check(
        "while its own copies still share its texels",
        np.allclose(loop_uvs(q), loop_uvs(copy), atol=1e-6),
    )

    # ---- one island folded over itself, a material a side -----------------
    reset()
    fold = strip("F", [material("matA", red), material("matB", blue)], (0, 1, 1), (0, 0.4, 0, 0.4))
    before = loop_uvs(fold)
    result = combine([fold])
    entry = TextureCombine.entry("kit")
    check(
        "every result is returned and recorded",
        sorted(result.get("results") or ()) == ["kit_matA", "kit_matB"]
        and [picture["material"] for picture in entry["pictures"]] == list(result["results"])
        and colors(fold) == "rbb",
        (result.get("results"), colors(fold)),
    )
    check(
        "the first is the one most faces wear, with its own maps",
        result["material"] == "kit_matB"
        and "kit_matB" in result["maps"]["baseColor"],
        (result["material"], result["maps"]),
    )
    again = tc.recombine("kit")
    check(
        "a re-combine makes the same ones",
        again.get("results") == result.get("results") and colors(fold) == "rbb",
        again.get("results"),
    )
    tc.restore("kit")
    check(
        "and a restore is exact",
        full_names(fold) == ["matA", "matB", "matB"]
        and np.allclose(loop_uvs(fold), before, atol=1e-7),
        full_names(fold),
    )

    # ---- in Edit Mode, what is read is what is being edited ---------------
    def edit_mode(o, mode="EDIT"):
        with btk.CoreUtils.window_context_override():
            bpy.context.view_layer.objects.active = o
            bpy.ops.object.mode_set(mode=mode)

    reset()
    a, q = pair()
    twin = bpy.data.objects.new("twin", q.data)
    bpy.context.collection.objects.link(twin)
    edit_mode(q)
    import bmesh

    bm = bmesh.from_edit_mesh(q.data)
    layer = bm.loops.layers.uv["UVMap"]
    for face in bm.faces:
        for loop in face.loops:
            loop[layer].uv.y += 0.5  # not in the mesh's own data yet
    bmesh.update_edit_mesh(q.data)
    inputs = attempt(lambda: tc.gather(["twin", a]))
    read = getattr(inputs, "shapes", {}).get("Q")
    check(
        "a gather in Edit Mode reads the edit, from any object that shows it",
        read is not None
        and abs(read["uvs"][:, 1].max() - 0.8) < 1e-6
        and len(read["face_material"]) == 3
        and q.mode == "EDIT",
        inputs if read is None else read["uvs"].tolist(),
    )
    combine([a, q])
    inputs = attempt(lambda: tc.inputs_for("kit"))
    check(
        "and so does an update's re-plan",
        sorted(getattr(inputs, "shapes", ())) == ["A", "Q"] and q.mode == "EDIT",
        inputs if isinstance(inputs, Exception) else q.mode,
    )
    edit_mode(q, "OBJECT")

    # ---- in Edit Mode, the mesh's data is stale: Object Mode for the run ---
    reset()
    a1, _, b = scene()
    with btk.CoreUtils.window_context_override():
        bpy.context.view_layer.objects.active = a1
        bpy.ops.object.mode_set(mode="EDIT")
    combine([a1, b])
    check(
        "a combine run from Edit Mode leaves it, and comes back to it",
        a1.mode == "EDIT" and worn(a1) == worn(b) == {"kit"},
        f"{a1.mode} {worn(a1)} {worn(b)}",
    )
    with btk.CoreUtils.window_context_override():
        bpy.ops.object.mode_set(mode="OBJECT")

    # ---- forget ------------------------------------------------------------
    reset()
    a1, _, b = scene()
    combine([a1, b])
    check(
        "forget drops the record and the fake users",
        TextureCombine.forget("kit")
        and TextureCombine.names() == []
        and not any(m.use_fake_user for m in bpy.data.materials),
        [m.name for m in bpy.data.materials if m.use_fake_user],
    )

    # ---- lightmaps ---------------------------------------------------------
    def lightmap_maps(*objects):
        for o in objects:
            layer = o.data.uv_layers.new(name="Lightmap", do_init=False)
            TextureCombine.HOST._set_loop_uvs(layer, loop_uvs(o))
            o.data.uv_layers.active = o.data.uv_layers["UVMap"]

    def atlas(name, value=0.5, size=16):
        path = os.path.join(tmp, name).replace("\\", "/")
        LightmapRecords.HOST.write_map(
            path, np.full((size, size, 3), value, np.float32)
        )
        return path

    reset()
    a1, _, b = scene()
    lightmap_maps(a1, b)
    shared = atlas("matA_Lightmap.exr")
    LightmapRecords.commit({"A1": shared, "B": shared}, written=False)
    result = combine([a1, b])
    check(
        "an atlas the objects own is renamed after the combine",
        result["lightmaps"].get("how") == "renamed"
        and LightmapRecords.lightmap_info("A1").get("map") == "kit_Lightmap.exr"
        and LightmapRecords.lightmap_info("B").get("map") == "kit_Lightmap.exr",
        result["lightmaps"],
    )
    # A copy: in the session until the file is saved, its home beside the
    # old one (LightmapRecords._stage).
    _kit = {p for n, _m, p in LightmapRecords._reads() if n in ("A1", "B")}
    check(
        "the renamed atlas is a copy beside the old one, which stays",
        len(_kit) == 1
        and all(os.path.isfile(p) for p in _kit)
        and {
            os.path.normcase(LightmapRecords._home(p)) for p in _kit
        } == {os.path.normcase(os.path.join(tmp, "kit_Lightmap.exr"))}
        and os.path.isfile(shared),
        _kit,
    )

    reset()
    a1, a2, b = scene()
    lightmap_maps(a1, a2, b)
    room = atlas("room_Lightmap.exr", value=0.25)
    LightmapRecords.commit(
        {"A1": room, "A2": room},
        scale_offsets={"A1": [0.5, 0.5, 0.0, 0.0], "A2": [0.5, 0.5, 0.5, 0.5]},
        written=False,
    )
    result = combine([a1, b])  # A2 keeps reading the room atlas
    moved = LightmapRecords.lightmap_info("A1")
    check(
        "a shared atlas is not renamed: the cells are re-packed",
        result["lightmaps"].get("how") == "repacked" and os.path.isfile(room),
        result["lightmaps"],
    )
    check(
        "the moved object reads the combine's own atlas",
        str(moved.get("map", "")).startswith("kit_Lightmap")
        and bool(moved.get("path"))
        and os.path.isfile(moved["path"]),
        moved,
    )
    # A1's cell is the room atlas's lower-left quarter (8 px of 16) plus a
    # 2 px gutter: the crop covers 0..1.25 of A1's own layout, so its solo
    # atlas binds A1 through that region -- uv * 0.8.
    so = [float(v) for v in moved.get("scaleOffset") or ()]
    check(
        "its rect is composed back onto its own layout (the crop's region)",
        np.allclose(so, [0.8, 0.8, 0.0, 0.0], atol=1e-6),
        so,
    )
    from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker

    texels = LightmapBaker._read_exr_top_down(moved["path"])[..., :3]
    check(
        "the re-packed atlas carries the object's own lighting",
        np.allclose(texels, 0.25, atol=2e-3),
        f"{float(texels.min()):.4f}..{float(texels.max()):.4f}",
    )
    check(
        "the object with no lightmap is listed",
        result["lightmaps"].get("unbaked") == ["B"],
        result["lightmaps"].get("unbaked"),
    )
    check(
        "the object left out keeps the old atlas",
        LightmapRecords.lightmap_info("A2").get("map") == "room_Lightmap.exr",
        LightmapRecords.lightmap_info("A2"),
    )

    reset()
    a1, a2, b = scene()
    lightmap_maps(a1, a2, b)
    own = atlas("matA_Lightmap.exr")
    held = atlas("kit_Lightmap.exr", value=0.25)
    LightmapRecords.commit({"A1": own, "B": own, "A2": held}, written=False)
    result = combine([a1, b])  # A2 reads kit_Lightmap.exr
    check(
        "a renamed atlas steps aside from a name another object reads",
        result["lightmaps"].get("map") == "kit_Lightmap_1.exr"
        and LightmapRecords.lightmap_info("A1").get("map") == "kit_Lightmap_1.exr"
        and LightmapRecords.lightmap_info("A2").get("map") == "kit_Lightmap.exr",
        result["lightmaps"],
    )

    # Review 2026-10-24: a file another .blend wrote under the combine's name
    # -- read by nothing here, so no claim -- was taken over at the save.
    reset()
    a1, a2, b = scene()
    lightmap_maps(a1, b)
    own = atlas("matA_Lightmap.exr")
    atlas("kit_Lightmap.exr", value=0.25)  # theirs
    # Another file's: no writer record here (the helper's write stamps one).
    LightmapRecords._save_writers(
        {k: v for k, v in LightmapRecords._writers().items() if k != "kit_lightmap.exr"}
    )
    LightmapRecords.commit({"A1": own, "B": own}, written=False)
    result = combine([a1, b])
    check(
        "a renamed atlas steps aside from another file's map of its name",
        result["lightmaps"].get("how") == "renamed"
        and result["lightmaps"].get("map") == "kit_Lightmap_1.exr"
        and LightmapRecords.lightmap_info("A1").get("map") == "kit_Lightmap_1.exr",
        result["lightmaps"],
    )

    # ---- what the shared Texture Combine panel asks beside the combine -------
    # (tentacle's ``slots/tools/texture_combine.py``; its gates, rows and report
    # are tentacle's ``test_texture_combine_panel``). Mirror of mayatk's
    # TestPanelSelection / TestTransferSelectionSides.
    from blendertk.uv_utils._uv_utils import UvUtils

    def pick(objs, active=None):
        with btk.CoreUtils.window_context_override():
            for o in list(bpy.context.view_layer.objects):
                o.select_set(o in objs)
            bpy.context.view_layer.objects.active = active

    def cube(name, x=0.0):
        bpy.ops.mesh.primitive_cube_add(location=(x, 0, 0))
        o = bpy.context.active_object
        o.name = name
        return o

    reset()
    a, b = plane("selA"), plane("selB", 2)
    pick([])
    check(
        "select takes objects (by name) and counts what exists",
        TextureCombine.select(["selA", "goneForever"]) == 1
        and [o.name for o in btk.CoreUtils.selected_objects()] == ["selA"],
    )
    check(
        "select with nothing that exists leaves the selection alone",
        TextureCombine.select(["goneForever"]) == 0
        and [o.name for o in btk.CoreUtils.selected_objects()] == ["selA"],
    )
    count = TextureCombine.select(["selB.f[0:0]"])
    check(
        "select puts a face component's object in Edit Mode with those faces",
        count == 1
        and b.mode == "EDIT"
        and TextureCombine.selected_faces() == ["selB.f[0:0]"],
        f"{count} {b.mode} {TextureCombine.selected_faces()}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "selected_faces holds none outside Edit Mode",
        TextureCombine.selected_faces() == [],
    )
    inputs = ptk.CombineInputs(transforms=["selA"])
    inputs.shapes["selA"] = {
        "materials": ["matX", "matY"],
        "face_material": np.array([0, 1, 1]),
        "transforms": ["selA"],
    }
    check(
        "material_faces names a material's faces as components",
        TextureCombine.material_faces(inputs, "matY") == ["selA.f[1:2]"]
        and TextureCombine.material_faces(inputs, "other") == [],
    )
    check(
        "leaf_name is the object's name, a component's object",
        TextureCombine.leaf_name("Cube.001.f[0:3]") == "Cube.001"
        and TextureCombine.leaf_name(a) == "selA",
    )
    engine = TextureCombine(log_level="WARNING")
    check(
        "default_name falls back to the caller's word",
        engine.default_name([]) == "combined"
        and engine.default_name([], fallback="transfer") == "transfer",
    )

    reset()
    a1, _a2, b = scene()
    check(
        "combine refuses a shader type (none to rebuild on), before any change",
        raises(lambda: combine([a1, b], assign_shader_type="standard_surface"))
        and TextureCombine.names() == []
        and TextureTransfer.shader_types() == {},
    )
    check(
        "TERMS speak of the active object and UV maps",
        TextureTransfer.TERMS["uv"] == "UV Map"
        and TextureTransfer.TERMS["first"] == "Active Mesh",
    )

    reset()
    s, t = cube("uvSrc"), cube("uvTgt", 3)
    check(
        "transfer_uvs reports each pair and how (mayatk's shape)",
        UvUtils.transfer_uvs([s], [t], match_by_similarity=False)
        == [("uvSrc", "uvTgt", "topology")],
    )

    def joined():
        """srcA (cube), srcB (sphere) and 'comb' = B joined with A."""
        reset()
        a = cube("srcA")
        bpy.ops.mesh.primitive_uv_sphere_add(segments=6, ring_count=4, location=(3, 0, 0))
        b = bpy.context.active_object
        b.name = "srcB"
        copies = []
        for o in (b, a):
            c = o.copy()
            c.data = o.data.copy()
            bpy.context.collection.objects.link(c)
            copies.append(c)
        with bpy.context.temp_override(
            active_object=copies[0], selected_editable_objects=copies
        ):
            bpy.ops.object.join()
        copies[0].name = "comb"
        return a, b, copies[0]

    def sides(mode="auto", stored=()):
        mode, source, targets = TextureTransfer.selection_sides(mode, stored)
        names = lambda objs: None if objs is None else [o.name for o in objs]  # noqa: E731
        return mode, names(source), names(targets)

    a, b, c = joined()
    pick([a, b, c], c)
    check(
        "All But Active: the active mesh is the target of every other",
        sides("last") == ("last", ["srcA", "srcB"], ["comb"])
        or sides("last") == ("last", ["srcB", "srcA"], ["comb"]),
        sides("last"),
    )
    pick([a, b, c], a)
    got = sides()
    check(
        "Auto finds the joined target whatever is active",
        got[0] == "last" and sorted(got[1]) == ["srcA", "srcB"] and got[2] == ["comb"],
        got,
    )
    pick([a], a)
    check("Auto reads one mesh as its own UV maps", sides() == ("uvset", None, ["srcA"]))
    pick([b, a], b)
    check(
        "Auto falls back to the active mesh as the source",
        sides() == ("first", ["srcB"], ["srcA"]),
        sides(),
    )
    pick([c], c)
    got = sides("auto", ["srcA", "srcB"])
    check(
        "Auto reads stored sources that match the selection",
        got[0] == "stored" and got[1] == ["srcA", "srcB"] and got[2] == ["comb"],
        got,
    )
    pick([a], a)
    check(
        "Auto ignores a stale capture and a deleted one",
        sides("auto", ["comb"]) == ("uvset", None, ["srcA"])
        and sides("auto", ["goneForever"]) == ("uvset", None, ["srcA"]),
    )
    d = cube("deselD", 9)
    pick([a, b], d)  # D active, not selected
    check(
        "a deselected active object is no side of the transfer",
        sides("first")[1] == [] and sides("last")[2] == [],
        f"{sides('first')} {sides('last')}",
    )
    pick([a, b], a)
    names = TextureTransfer.capture_sources()
    check(
        "capture stores names; live_sources skips the deleted",
        sorted(names) == ["srcA", "srcB"]
        and [o.name for o in TextureTransfer.live_sources(["srcA", "goneForever"])]
        == ["srcA"],
        names,
    )

    # ---- the panel's Transfer run (TextureCombine.run_transfer) ------------
    # pythontk's TransferRun over BlenderTransferHost; the run's decisions are
    # pinned in pythontk's test_uv_transfer_run.
    from blendertk.uv_utils.texture_combine._transfer_host import (
        BlenderTransferHost,
    )

    reset()
    run_src, run_tgt = cube("runSrc"), cube("runTgt", 3)
    pick([run_src, run_tgt], run_src)
    result = TextureCombine().run_transfer(source="first", transfer="uvs")
    check(
        "the run reads the active mesh as the source and moves its UVs",
        isinstance(result, ptk.TransferResult)
        and result.refusal is None
        and result.uvs == [("runSrc", "runTgt", "topology")],
        result,
    )
    pick([])
    result = TextureCombine().run_transfer(source="first", transfer="uvs")
    check("an empty selection is a refusal, not a raise", result.refusal == "pick_first")

    class _Sub(TextureTransfer):
        pass

    run_host = BlenderTransferHost(transfers=_Sub)
    check(
        "the adapter answers the library's operations",
        isinstance(run_host, ptk.TransferHost)
        and isinstance(run_host.texture_transfer(), _Sub)
        and run_host.has_lightmap(run_src) is False
        and run_host.default_name([run_src]) == "runSrc",
        run_host.default_name([run_src]),
    )

    reset()
    artifacts.cleanup()

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
print("\n===TEXTURE-COMBINE===")
print("\n".join(lines))
print(
    f"===RESULT: {'PASS' if ok else 'FAIL'}=== "
    f"({sum(1 for line in lines if line.startswith('OK'))}/{len(lines)})"
)
