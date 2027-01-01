"""blendertk.rig_utils._rig_graph_matrices -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_matrices.py

A ``transform/matrix`` record no Child Of says is a Geometry Nodes tree of the source's
own math (schema 15.23): a space switch (Maya's ``blendMatrix`` of its spaces) and a
derived node's world (a ``multMatrix`` a distance reads). Each is checked against Maya's
math, then read back as the record it was built from.
"""

import os
import sys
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
    import math

    import bpy
    import pythontk as ptk
    from mathutils import Matrix

    from blendertk.rig_utils._carried import Carried
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    IDENTITY = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
    SHIFT = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 4.0, 1.0]  # row order: z 4
    SWITCH = "blend(blend(k0, inverse(a), select((b) == (1), 1, 0)), k1 * inverse(a), select((b) == (2), 1, 0))"
    SOURCE = {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}

    def scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        return bpy.context.scene.collection

    def empty(coll, name, loc=(0, 0, 0), parent=None):
        o = bpy.data.objects.new(name, None)
        coll.objects.link(o)
        o.parent, o.location = parent, loc
        return o

    def graph(nodes, *records):
        return {"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": [{"id": n} for n in nodes], "records": list(records)}

    def at(obj):
        bpy.context.view_layer.update()
        return tuple(round(v, 5) for v in obj.matrix_world.translation)

    def switched(expr=SWITCH, constants=(IDENTITY, SHIFT), builder=None):
        """``sbox`` under ``stop``, placed by its parent, the world, or a place off it, as
        ``sdial["space"]`` says (pythontk's ``test_a_space_switch_is_one_blendMatrix``)."""
        coll = scene()
        top = empty(coll, "stop")
        box = empty(coll, "sbox", (1, 2, 0), top)
        dial = empty(coll, "sdial")
        dial["space"] = 0.0
        record = {
            "id": "r_s", "shape": "transform", "op": "matrix", "name": "sbox_space_BLND",
            "target": {"id": "/stop/sbox", "channels": ["offset_parent"]},
            "sources": [{"id": "/stop", "role": "a"}, {"plug": "/sdial.space", "role": "b"}],
            "params": {"expr": expr, "constants": [list(c) for c in constants]},
        }  # fmt: skip
        res = (builder or RigGraphBuilder()).build(graph(["/stop", "/stop/sbox", "/sdial"], record), [top, box, dial])
        return res, top, box, dial

    res, top, box, dial = switched()
    places = []
    top.location.y = 50.0
    for space in (0.0, 1.0, 2.0):
        dial["space"] = space
        dial.update_tag()
        places.append(at(box))
    trees = [m.node_group.name for o in bpy.data.objects for m in o.modifiers if m.type == "NODES"]
    cons = [(c.type, c.name) for c in box.constraints]
    check(
        "a space switch is one node tree on the node it places, its parent's, the world's or a place off the world",
        res["built"] == ["r_s"] and places == [(1.0, 52.0, 0.0), (1.0, 2.0, 0.0), (1.0, 2.0, 4.0)]
        and cons == [("GEOMETRY_ATTRIBUTE", "sbox_space_BLND")] and trees == ["sbox_space_BLND"],
        f"built={res['built']} places={places} cons={cons} trees={trees} report={[e for e in res['report'] if e.get('kind') != 'built']}",
    )  # fmt: skip

    # Read back as the file a writer makes states it: each constant in its centimeters
    # (the graph's 4 m, 400), each weight as the reader says one.
    filed = ptk.SceneCrossing(SOURCE["up_axis"])  # up as the graph's own world is
    (read,) = [r for r in RigGraphExtractor(filed).extract()["records"] if r["op"] == "matrix"] or [{}]
    said = "blend(blend(k0, inverse(a), select(b == 1.0, 1.0, 0.0)), k1 * inverse(a), select(b == 2.0, 1.0, 0.0))"
    check(
        "and reads back as the record it was built from",
        (read.get("params", {}).get("expr"), read.get("name"), read.get("target"), read.get("params", {}).get("constants"))
        == (said, "sbox_space_BLND", {"id": "/stop/sbox", "channels": ["offset_parent"]}, [IDENTITY, SHIFT[:14] + [400.0, 1.0]])
        and sorted((s["role"], s.get("id") or s.get("plug")) for s in read.get("sources", [])) == [("a", "/stop"), ("b", "/sdial.space")],
        read,
    )  # fmt: skip

    # Bug, fixed 2026-12-27: a person takes a link out of the tree, and the reader met a fault of
    # its own (an AttributeError) where it had to say what is missing.
    (tree,) = [m.node_group for o in bpy.data.objects for m in o.modifiers if m.type == "NODES"]
    tree.links.remove(next(link for link in tree.links if link.to_node.bl_idname == "FunctionNodeMatrixMultiply"))
    reader = RigGraphExtractor(filed)
    left = [(r["op"], r["target"]) for r in reader.extract()["records"]]
    check("a tree with a link taken out is said to be no matrix, and why", left == [("opaque", {"ids": ["/stop/sbox"]})] and any("fed by nothing" in said for said in reader.notices), (left, reader.notices))

    # Part of the way: Maya's blendMatrix mixes the parts (translation and scale
    # straight, the turn the shortest arc), which a matrix lerp does too.
    res, top, box, dial = switched("blend(k0, inverse(a), b)", (IDENTITY,))
    top.location, top.rotation_euler, top.scale = (0.0, 50.0, 3.0), (0.4, -0.3, 1.1), (1.5, 1.5, 1.5)
    gap = 0.0
    for weight in (0.0, 0.25, 0.5, 0.9, 1.0):
        dial["space"] = weight
        dial.update_tag()
        bpy.context.view_layer.update()
        parent = top.matrix_world.copy()
        want = parent @ Matrix.Identity(4).lerp(parent.inverted(), weight) @ Matrix.Translation((1, 2, 0))
        gap = max(gap, ptk.RigVerify.worst((box.matrix_world.col[i] - want.col[i]).length for i in range(4)))
    check("and blends part of the way as Maya's blendMatrix does", res["built"] == ["r_s"] and gap < 1e-4, f"gap={gap:.2e}")

    # A derived node: a world in another's frame that only a distance reads.
    coll = scene()
    lead, top, origin, goal = (empty(coll, n, at_) for n, at_ in (("dlead", (3, 0, 0)), ("dtop", (0, 5, 0)), ("dorigin", (0, 0, 0)), ("dgoal", (0, 0, 0))))
    records = [
        {
            "id": "r_d", "shape": "transform", "op": "matrix", "target": {"id": "#ds_MM", "channels": ["world"]},
            "sources": [{"id": "/dlead", "role": "a"}, {"id": "/dtop", "role": "b"}], "params": {"expr": "a * inverse(b)"},
        },
        {
            "id": "r_g", "shape": "channel", "op": "expr", "target": "/dgoal.scale.x",
            "sources": [{"measure": "distance", "id": "#ds_MM", "to": "/dorigin", "role": "a"}], "params": {"expr": "a / 10"},
        },
    ]  # fmt: skip
    built = RigGraphBuilder().build({**graph(["/dlead", "/dtop", "/dorigin", "/dgoal"], *records), "nodes": [{"id": n} for n in ("/dlead", "/dtop", "/dorigin", "/dgoal")] + [{"id": "#ds_MM", "kind": "derived"}]}, [lead, top, origin, goal])
    sizes = []
    for x in (3.0, 6.0):
        lead.location.x = x
        bpy.context.view_layer.update()
        sizes.append(round(goal.scale.x, 5))
    carrier = bpy.data.objects.get("ds_MM")
    check(
        "a derived node's world is an empty under its name, which a distance reads",
        sorted(built["built"]) == ["r_d", "r_g"] and carrier is not None and sizes == [round(math.sqrt(34) / 10, 5), round(math.sqrt(61) / 10, 5)],
        f"built={built['built']} carrier={carrier} sizes={sizes} report={[e for e in built['report'] if e.get('kind') != 'built']}",
    )  # fmt: skip
    out = RigGraphExtractor(filed).extract()
    derived = [r for r in out["records"] if r["op"] == "matrix"]
    read_g = [r for r in out["records"] if r["target"] == "/dgoal.scale.x"]
    check(
        "and reads back as that node and its record",
        [(r["target"], r["params"]["expr"], sorted((s["role"], s["id"]) for s in r["sources"])) for r in derived]
        == [({"id": "#ds_MM", "channels": ["world"]}, "a * inverse(b)", [("a", "/dlead"), ("b", "/dtop")])]
        and {"id": "#ds_MM", "path": "ds_MM", "kind": "derived"} in out["nodes"]
        and [s.get("id") for r in read_g for s in r["sources"]] == ["#ds_MM"],
        f"derived={derived} goal={read_g}",
    )  # fmt: skip

    # A node that follows another in its moving parent's stead (each joint of a tube follows its
    # tweak control) is a Child Of, which reads back as the matrix it was, and as no stack.
    coll = scene()
    top, ctl = empty(coll, "ftop"), empty(coll, "fctl", (0, 3, 0))
    box = empty(coll, "fbox", (1, 2, 0), top)
    for frame, x in ((1, 0.0), (10, 5.0)):
        top.location.x = x
        top.keyframe_insert("location", frame=frame)
    bpy.context.view_layer.update()
    follows = {
        "id": "r_f", "shape": "transform", "op": "matrix", "target": {"id": "/ftop/fbox", "channels": ["offset_parent"]},
        "sources": [{"id": "/fctl", "role": "a"}, {"id": "/ftop", "role": "b"}], "params": {"expr": "a * inverse(b)"},
    }  # fmt: skip
    res = RigGraphBuilder().build(graph(["/ftop", "/ftop/fbox", "/fctl"], follows), [top, box, ctl])
    out = RigGraphExtractor()
    read = [(r["op"], r["params"].get("expr")) for r in out.extract()["records"]]
    check(
        "a node that follows another in its moving parent's stead reads back as its matrix",
        [c.type for c in box.constraints] == ["CHILD_OF"] and read == [("matrix", "a * inverse(b)")] and out.notices == [],
        f"cons={[c.type for c in box.constraints]} read={read} notices={out.notices} report={[e for e in res['report'] if e.get('kind') != 'built']}",
    )

    # A record taken back leaves none of the data it made: its tree, and the mesh it ran on.
    taker = RigGraphBuilder()
    res, top, box, dial = switched(builder=taker)
    made = (len(bpy.data.node_groups), len(bpy.data.meshes))
    taker.remove("r_s")
    left = (len(bpy.data.node_groups), len(bpy.data.meshes), sorted(o.name for o in bpy.data.objects))
    check(
        "a matrix record taken back leaves neither its tree nor the mesh it ran on",
        res["built"] == ["r_s"] and all(made) and left == (0, 0, ["sbox", "sdial", "stop"]),
        f"made={made} left={left}",
    )

    # Bug, fixed 2026-12-23: a node its whole matrix is wired into has a shear no channel here
    # holds. Placed by the tree it shows it, and what it holds stands beneath it; taken back, it
    # carries what it arrived with again.
    coll = scene()
    top = empty(coll, "wtop", (0, 0, 2))
    lead = empty(coll, "lead", (3, 1, 0), top)
    lead.rotation_euler, top.scale = (0.2, 0.3, 0.5), (1, 2.5, 1)
    whole = bpy.data.objects.new("whole", bpy.data.meshes.new("whole"))
    coll.objects.link(whole)
    whole.scale = (1.0, 1.5, 0.8)
    kid = empty(coll, "wkid", (1, 2, 3), whole)
    kid.matrix_parent_inverse = Matrix.Rotation(0.4, 4, "Y")
    hung = kid.matrix_parent_inverse.copy()
    Carried.apply(whole, dict(zip(ptk.MaNodes.CARRIED, (0.4, 0.1, -0.3))))
    Carried.hang(whole)
    bpy.context.view_layer.update()
    arrived = (Carried.world(whole), kid.matrix_world.copy())
    near = lambda pair, other: all(ptk.RigVerify.worst(abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q)) < 1e-5 for a, b in zip(pair, other))
    placed = {
        "id": "r_w", "shape": "transform", "op": "matrix", "name": "whole_DM", "target": {"id": "/whole", "channels": list(ptk.RigGraph.OWN)},
        "sources": [{"id": "/wtop/lead", "role": "a"}], "params": {"expr": "a"},
    }  # fmt: skip
    taker = RigGraphBuilder()
    res = taker.build(graph(["/wtop", "/wtop/lead", "/whole", "/whole/wkid"], placed), [top, lead, whole, kid])
    bpy.context.view_layer.update()
    stands = near((whole.matrix_world, kid.matrix_world), (lead.matrix_world, lead.matrix_world @ hung @ kid.matrix_basis))
    check("a node placed whole shows the shear it is given, and holds what it holds beneath it", res["built"] == ["r_w"] and stands, (res["report"], whole.matrix_world, lead.matrix_world))
    check("with no shear of its own beside it", Carried.values(whole) is None and not whole.modifiers, list(whole.keys()))
    read = [(r["op"], r["name"], r["target"], r["params"]["expr"]) for r in RigGraphExtractor().extract()["records"]]
    check("and reads back as its matrix", read == [("matrix", "whole_DM", placed["target"], "a")], read)
    taker.remove("r_w")
    bpy.context.view_layer.update()
    check("taken back, it carries the shear it arrived with", near((Carried.world(whole), kid.matrix_world), arrived) and [m.name for m in whole.modifiers] == [Carried.MODIFIER], list(whole.items()))
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
