"""blendertk.rig_utils._rig_graph_programs -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_programs.py

A rig graph's ``program`` (``ptk.RigProgram``) built as a Geometry Nodes tree of no
Python (schema 15.23). The node each word is built of is measured, not named, so the
test holds the result: every word of the form, on every type it takes, every
statement, and the articulated arm's solver agree with the reference.
"""

import itertools
import json
import os
import random
import struct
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


def single(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def evaluate(group, inputs, frame=1, tables=()):
    """The tree's outputs, in order, on *inputs* (``{k: number}``) at *frame*, its mesh
    holding *tables*: three to a point, its ``O``'s x, y and z."""
    mesh = bpy.data.meshes.new("program_holder")
    _ProgramTable.hold(mesh, tables)
    holder = bpy.data.objects.new("program_holder", mesh)
    bpy.context.scene.collection.objects.link(holder)
    try:
        modifier = holder.modifiers.new("program", "NODES")
        modifier.node_group = group
        given = NodeInputs(modifier)
        for item in group.interface.items_tree:
            if getattr(item, "in_out", None) == "INPUT" and item.name.startswith("I"):
                given[item.identifier] = float(inputs[int(item.name[1:])])
        bpy.context.scene.frame_set(frame)
        holder.update_tag()
        graph = bpy.context.evaluated_depsgraph_get()
        graph.update()
        evaluated = holder.evaluated_get(graph)
        measured = evaluated.to_mesh()
        try:
            return [value for vertex in measured.attributes["O"].data for value in vertex.vector]
        finally:
            evaluated.to_mesh_clear()
    finally:
        bpy.data.objects.remove(holder)
        bpy.data.meshes.remove(mesh)


def close(want, got):
    return abs(want - got) <= 1e-5 * (1.0 + abs(want))


try:
    import bpy
    import pythontk as ptk
    from blendertk.node_utils._node_groups import NodeInputs
    from blendertk.rig_utils._rig_graph_program_tables import _ProgramTable
    from blendertk.rig_utils._rig_graph_programs import _ProgramNodes, _ProgramTree

    # -- every word, on every type it takes ----------------------------------------
    cases, body, used = [], [], [0]

    WIDTH = {"float": 1, "Vec": 3, "Rot": 4}

    def arg(kind):
        ks = list(range(used[0], used[0] + WIDTH[kind]))
        used[0] += WIDTH[kind]
        reads = ", ".join(f"I[{k}]" for k in ks)
        return reads if kind == "float" else f"{kind}({reads})", ks

    def given(kind, ks, inputs):
        return inputs[ks[0]] if kind == "float" else getattr(ptk.RigProgram, kind)(*(inputs[k] for k in ks))

    def agrees(result, want, got):
        """A turn by either of the two quaternions it has."""
        sides = (1.0, -1.0) if result == "Rot" else (1.0,)
        return any(all(close(side * w, g) for w, g in zip(want, got)) for side in sides)

    for word in ptk.RigProgram.CALLS:
        # How many operands each word takes is the form's to say, declared once.
        arities = [len(ptk.RigProgram.DEFINED[word][0])] if word in ptk.RigProgram.DEFINED else sorted({len(form) for form in ptk.RigProgram.SIGNATURES[word][1]})
        for arity in arities:
            holes = ", ".join(_ProgramNodes.HOLES[:arity])
            for types in itertools.product(WIDTH, repeat=arity):
                shape = f"{word}({holes})"
                result = _ProgramNodes.typed(shape, types)
                if result is None or word in ("float", "int") and types != ("float",):
                    continue
                said, reads = zip(*(arg(kind) for kind in types))
                local = f"w{len(cases)}"
                body.append(f"{local}: {result} = {word}({', '.join(said)})")
                parts = [f"{local}.{axis}" for axis in "xyzw"[: WIDTH[result]]] if result in ("Vec", "Rot") else [f"float({local})" if result == "int" else f"(1.0 if {local} else 0.0)" if result == "bool" else local]
                first = len([o for c in cases for o in c[3]])
                outs = list(range(first, first + len(parts)))
                body.extend(f"O[{o}] = {part}" for o, part in zip(outs, parts))
                cases.append((shape, types, reads, outs, result))
    words = {case[0].split("(")[0] for case in cases}
    check("every word of the form is tried", words == set(ptk.RigProgram.CALLS), sorted(set(ptk.RigProgram.CALLS) - words))
    text = "\n".join(body)
    check("the words' program is a program", not ptk.RigProgram.validate(text), ptk.RigProgram.validate(text)[:3])
    group = _ProgramTree().build(text, "program_words")
    chance, wrong, compared = random.Random(9), {}, {case[0] + str(case[1]): 0 for case in cases}
    for trial in range(16):  # half the sets positive, where logarithms and roots have values
        low = 0.05 if trial % 2 else -0.95
        inputs = {k: single(chance.uniform(low, 0.95) if chance.random() < 0.7 else chance.uniform(low * 6.0, 6.0)) for k in range(used[0])}
        got = evaluate(group, inputs)
        for shape, types, reads, outs, result in cases:
            values = {}
            for hole, (kind, ks) in enumerate(zip(types, reads)):
                values[_ProgramNodes.HOLES[hole]] = given(kind, ks, inputs)
            want = ptk.RigProgram.value(shape, values)
            if want is None:
                continue
            parts = list(want) if result in ("Vec", "Rot") else [float(want)]
            compared[shape + str(types)] += 1
            if not agrees(result, parts, [got[o] for o in outs]):
                wrong[shape + str(types)] = (parts, [got[o] for o in outs])
    check("every word agrees with the reference on every type it takes", not wrong, list(wrong.items())[:4])
    check("and each was compared where the reference has a value", all(compared.values()), [k for k, v in compared.items() if not v])

    # -- every statement ---------------------------------------------------------------
    PROGRAMS = {
        "branches": "x: float = I[0]\nif x > 0.5:\n    x = x * 2.0\nelif x < -0.5:\n    x = -x\nelse:\n    x = 0.0\nO[0] = x\nO[1] = 1.0 if I[1] > 0 and I[0] < 1 else 2.0\nb: bool = I[1] > 0.2 or not I[0] > 0\nO[2] = 3.0 if b else -3.0",
        "a loop that skips and stops": "s: float = 0.0\ni: int = 0\nwhile i < 10:\n    i = i + 1\n    if i == 3:\n        continue\n    if s > I[0] * 4.0 + 8.0:\n        break\n    s = s + i * 0.5\nO[0] = s\nO[1] = float(i)",
        "loops in loops, and a return": "t: float = 0.0\na: int = 0\nwhile a < 4:\n    b: int = 0\n    while b <= 3:\n        if b == a:\n            b = b + 1\n            continue\n        t = t + a * b + I[0]\n        b = b + 1\n    a = a + 1\n    if t > 20.0:\n        return\nO[0] = t\nO[1] = 7.0",
        "a loop's values at its break": "s: float = I[0]\nk: int = 0\nok: int = 0\nbest: float = 9.0\nwhile k < 6:\n    g: float = s * 0.5 + I[1]\n    if abs(g) < best:\n        best = abs(g)\n        ok = ok + 1\n        if best < 0.6:\n            s = g * 10.0\n            break\n    s = g\n    k = k + 1\nif ok > 1:\n    O[1] = best\n    if k > 2:\n        O[2] = s\n        return\n    O[2] = -s\nO[0] = s + k\nO[3] = 1.0",
        "loops under a branch": "d: float = 0.0\nn: int = 0\nif I[0] > 0.0:\n    n = 0\n    while n < 3:\n        d = d + I[1]\n        n = n + 1\nelse:\n    d = 1.0\n    n = 0\n    while n < 5:\n        if d > 4.0:\n            break\n        d = d * 2.0\n        n = n + 1\nO[0] = d\nO[1] = float(n)",
        "turns": "r: Rot = euler(Vec(I[0], I[1], I[2]))\nstill: Rot = Rot(0.0, 0.6, 0.0, 0.8)\nn: int = 0\nwhile n < 3:\n    if I[1] > 0.0:\n        r = r * still\n    else:\n        r = about(Vec(1.0, I[0], 0.5), I[2]) * inverse(r)\n    n = n + 1\nv: Vec = Vec(1.0, 2.0, 3.0) * slerp(r, still, 0.25) * blend(r, still, 0.4, 0.6)\nO[0] = v.x\nO[1] = v.y\nO[2] = v.z\nO[3] = abs(r.w)\nw: Vec = Vec(I[0], 1.0, 0.0) * between(v, Vec(0.0, 1.0, 0.0))\nO[4] = w.x\nO[5] = w.y",
        # A local of these names was the output, or the loop's own flag, of the tree. Fixed: 2026-12-23
        "locals named as the tree's own": "O0: float = I[0]\nO[0] = 2.0 * O0\n_brk1: float = I[1]\ni: int = 0\nwhile i < 5:\n    i = i + 1\n    O0 = O0 + _brk1\n    if O0 > 2.0:\n        break\nO[1] = O0\nO[2] = _brk1",
        "whole numbers, vectors and the clock": "k: int = int(I[0] * 5.0)\nm: int = k / 3\nO[0] = float(m)\nO[1] = k % 4\nv: Vec = Vec(I[1], 2.0, I[0]) ^ Vec(0.0, 0.0, 1.0)\nO[2] = v.y + v * v\nO[3] = frame * 0.5 + time",
    }
    fps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
    for name, text in PROGRAMS.items():
        group = _ProgramTree().build(text, f"program_{len(name)}")
        outs, worst = ptk.RigProgram.outputs(text), 0.0
        for _ in range(6):
            inputs = {k: single(chance.uniform(-3.0, 3.0)) for k in ptk.RigProgram.inputs(text)}
            frame = chance.randint(1, 40)
            want = ptk.RigProgram.run(text, inputs, float(frame), frame / fps)
            got = evaluate(group, inputs, frame)
            worst = ptk.RigVerify.worst([worst] + [abs(want.get(k, 0.0) - g) / (1.0 + abs(want.get(k, 0.0))) for k, g in zip(outs, got)])
        check(f"{name}: the tree agrees with the reference", worst <= 1e-5, f"worst {worst:.2e}")

    try:
        _ProgramTree().build("s: float = 0.0\nwhile s < 4.0:\n    s = s + I[0]\nO[0] = s", "program_endless")
        refused = None
    except ptk.RigRefusal as error:
        refused = str(error)
    check("a loop whose text states no count of its turns is refused", refused is not None, refused)

    # What does not run costs nothing. Every set was a Switch of its own, so a loop that had
    # ended still worked out each: the arm's solver took 230 ms a frame, and takes 4.
    # Fixed: 2026-12-22
    text = "s: float = I[0]\ni: int = 0\na: float = 0.0\nwhile i < 32:\n    if s < 0.1:\n        break\n    a = s * 2.0\n    a = a + 1.0\n    a = a * s\n    s = a * 0.01\n    i = i + 1\nO[0] = s"
    group = _ProgramTree().build(text, "program_ended")
    (zone,) = [node for tree in bpy.data.node_groups if tree.name.lstrip(".").startswith("program_ended") for node in tree.nodes if node.bl_idname == "GeometryNodeRepeatOutput"]
    check("a loop hands on what the next turn or what follows reads, no more", {item.name for item in zone.repeat_items} - {"Geometry"} == {"stop 1", "i", "s"}, [item.name for item in zone.repeat_items])
    ends = [link.from_node.bl_idname for socket in zone.inputs for link in socket.links]
    check("and each is one Switch past the whole turn", ends == ["GeometryNodeSwitch"] * 3, ends)

    # A turn is one node, and a word of many nodes one group a file holds once, whoever calls
    # it. Written out at each use, a character's seven programs were 327 groups of 16093 nodes,
    # of which 161 differed, and took minutes to build.
    # Fixed: 2026-12-23
    for group in list(bpy.data.node_groups):
        bpy.data.node_groups.remove(group)
    text = "r: Rot = between(Vec(I[0], 1.0, 0.0), Vec(0.0, I[1], 1.0))\nv: Vec = Vec(I[0], I[1], 1.0) * r * r\nO[0] = v.x\nO[1] = v.y"
    for name in ("word_one", "word_two"):
        _ProgramTree().build(text.replace("1.0)\nO", "2.0)\nO") if name == "word_two" else text, name)
    shared = [tree for tree in bpy.data.node_groups if [item.name for item in tree.interface.items_tree] == ["Value", "a", "b"]]
    calls = [node for tree in bpy.data.node_groups for node in tree.nodes if getattr(node, "node_tree", None) in shared]
    check("a defined word is one group, which each program of a file calls", (len(shared), len(calls)) == (1, 2), ([tree.name for tree in shared], len(calls)))
    turned = [node.bl_idname for tree in bpy.data.node_groups if tree.name.startswith(".word_one") for node in tree.nodes if node.bl_idname == "FunctionNodeRotateVector"]
    check("and a turn of a vector is one node", len(turned) == 2, turned)

    # -- a table it reads ----------------------------------------------------------------
    # HumanIK's measured tables, points and a series: data of the mesh its modifier is on,
    # which one group reads whatever a table's size. Written out as ramps, one read of the
    # first was a group of 700 nodes.
    line = {"axes": [[0.5, 0.9, 1.0]], "values": [2.0, -1.0, 4.0]}
    tables = [ptk.MaHumanIk.give_table(), line, {"domain": [[-1.0, 3.0], [0.0, 2.0]], "terms": [[0.5, -1.0, 0.25], [2.0, 0.0, 1.5]]}]
    TABLES = "s: float = I[0] * 0.25\nO[0] = lookup(0, s, I[1] * 8.0)\nO[1] = lookup(1, I[2]) + lookup(1, I[0])\nO[2] = lookup(2, I[0], I[2])"
    ends = [(at, along, 0.5 + 0.5 * (at > 0)) for at in (-9.0, 0.0, 1.0, 4.0, 99.0) for along in (-9.0, 0.0, 0.5, 20.0, 99.0)]
    reads = [(chance.uniform(-0.5, 4.5), chance.uniform(-2.0, 25.0), chance.uniform(0.4, 1.05)) for _ in range(12)] + [(2.0, 7.5, 0.93), *ends]

    def table_error(text, group, tables):
        worst = 0.0
        for at in reads:
            inputs = {k: single(v) for k, v in enumerate(at)}
            want = ptk.RigProgram.run(text, inputs, tables=tables)
            worst = ptk.RigVerify.worst([worst] + [abs(want[k] - g) / (1.0 + abs(want[k])) for k, g in zip(want, evaluate(group, inputs, tables=tables))])
        return worst

    held = len(bpy.data.node_groups)
    group = _ProgramTree().build(TABLES, "program_tables", tables)
    worst = table_error(TABLES, group, tables)
    check("a table it reads agrees with the reference, corners and past its ends included", worst <= 2e-5, f"worst {worst:.2e}")
    # Its own group and the one within it, the one that reads points by one axis, by two, and
    # the one that reads a series.
    made = {tree.name: len(tree.nodes) for tree in bpy.data.node_groups if tree.name.split(".")[0] in ("Table", "Series")}
    check("and is a group of the file's, not nodes of its own", len(bpy.data.node_groups) - held == 5 and len(made) == 3 and max(made.values()) < 50, made)

    # -- the articulated arm's solver ---------------------------------------------------
    with open(os.path.join(MONO, "pythontk", "tests", "fixtures", "articulated_solver.json"), encoding="utf-8") as file:
        solver = json.load(file)
    group = _ProgramTree().build(solver["program"], "program_articulated")
    outs, worst = ptk.RigProgram.outputs(solver["program"]), 0.0
    for case in solver["cases"]:
        bpy.context.scene.render.fps = int(round(case["frame"] / case["time"]))
        got = evaluate(group, {int(k): v for k, v in case["inputs"].items()}, int(case["frame"]))
        worst = ptk.RigVerify.worst([worst] + [abs(case["want"][str(k)] - g) for k, g in zip(outs, got)])
    check("the articulated arm's solver agrees with Maya's own evaluation", worst <= 1e-4, f"worst {worst:.2e} (degrees and cm)")
    check("its 16 outputs ride 6 points, three to each", len(got) == 18, len(got))
    check("and holds no Python", not any(node.bl_idname in ("GeometryNodeScript",) for tree in bpy.data.node_groups for node in tree.nodes) and not bpy.data.texts, len(bpy.data.texts))

    # -- read back: a tree is the program it computes ------------------------------------
    import ast

    from blendertk.rig_utils._rig_graph_program_reading import _ProgramReading

    def apart(a, b, outs, reads):
        """How far programs *a* and *b* give apart, on random inputs and frames."""
        worst = 0.0
        for _ in range(6):
            inputs = {k: single(chance.uniform(-3.0, 3.0)) for k in reads}
            frame = chance.randint(1, 40)
            want = ptk.RigProgram.run(a, inputs, float(frame), frame / fps)
            got = ptk.RigProgram.run(b, inputs, float(frame), frame / fps)
            worst = ptk.RigVerify.worst([worst] + [abs(want.get(k, 0.0) - got.get(k, 0.0)) / (1.0 + abs(want.get(k, 0.0))) for k in outs])
        return worst

    for name, text in PROGRAMS.items():
        outs = ptk.RigProgram.outputs(text)
        said = _ProgramReading().read(_ProgramTree().build(text, f"read_{len(name)}"), outs)
        again = _ProgramReading().read(_ProgramTree().build(said, f"again_{len(name)}"), outs)
        check(f"{name}: read back, the tree is the program it was built of", apart(text, said, outs, ptk.RigProgram.inputs(text)) <= 1e-5, said[:300])
        check(f"{name}: and built and read again, still", apart(text, again, outs, ptk.RigProgram.inputs(text)) <= 1e-5, again[:300])
    turns = _ProgramReading().read(_ProgramTree().build(PROGRAMS["turns"], "read_turns"), ptk.RigProgram.outputs(PROGRAMS["turns"]))
    words = {node.func.id for node in ast.walk(ast.parse(turns)) if isinstance(node, ast.Call)}
    check("a turn reads back as one, a shared word as the word", ": Rot = " in turns and {"slerp", "blend", "between"} <= words and len(turns) < 1500, turns)
    # A tree of the older form, or one a person changed, is still the program it computes.
    group = _ProgramTree().build("O[0] = angle(Vec(I[0], 1.0, 0.0) * between(Vec(I[1], 1.0, 0.0), Vec(0.0, 0.0, 1.0)), Vec(0.0, 1.0, 0.0))", "read_changed")
    changed = "O[0] = angle(Vec(I[0], 1.0, 0.0) * inverse(between(Vec(I[1], 1.0, 0.0), Vec(0.0, 0.0, 1.0))), Vec(0.0, 1.0, 0.0))"
    (word,) = {node.node_tree for tree in bpy.data.node_groups if tree.name.startswith(".read_changed") for node in tree.nodes if getattr(node, "node_tree", None) and node.node_tree.name.startswith("between")}
    own = word.copy()
    (leave,) = [node for node in own.nodes if node.bl_idname == "NodeGroupOutput"]
    invert, given_on = own.nodes.new("FunctionNodeInvertRotation"), leave.inputs[0].links[0].from_socket
    own.links.new(given_on, invert.inputs[0])
    own.links.new(invert.outputs[0], leave.inputs[0])
    for tree in bpy.data.node_groups:
        if tree.name.startswith(".read_changed"):
            for node in tree.nodes:
                if getattr(node, "node_tree", None) == word:
                    node.node_tree = own
    said = _ProgramReading().read(group, [0])
    check("a word's group a person rewired is read as what it computes now", apart(changed, said, [0], [0, 1]) <= 1e-5, said[:300])
    for place, count in ((None, 3), ([1], 1)):
        mesh = bpy.data.meshes.new("read_tables")
        _ProgramTable.hold(mesh, tables)
        reading = _ProgramReading(mesh)
        said = reading.read(_ProgramTree().build(TABLES, "read_tables", tables), place or [0, 1, 2])
        worst = ptk.RigVerify.worst(abs(ptk.RigProgram.run(TABLES, dict(enumerate(at)), tables=tables)[k] - ptk.RigProgram.run(said, dict(enumerate(at)), tables=reading.tables)[k]) for at in reads for k in place or (0, 1, 2))
        check("a table reads back as the data it is, one a program does not read left out", worst <= 2e-5 and len(reading.tables) == count and "lookup(0, " in said and len(said) < 400, f"worst {worst:.2e}; {len(reading.tables)} tables; {said}")
    check("its numbers as they were written", reading.tables == [line], reading.tables)
    # Bug, fixed 2026-12-27: a person takes a node out of a program's tree, and the reader met a fault
    # of its own (a StopIteration, an IndexError) where it had to say what is gone.
    for kind, inner in (("GeometryNodeStoreNamedAttribute", False), ("GeometryNodeIndexSwitch", False), ("GeometryNodeRepeatInput", True), ("NodeGroupOutput", True)):
        cut = _ProgramTree().build(PROGRAMS["a loop that skips and stops"], f"cut_{kind}")
        tree = next(tree for tree in bpy.data.node_groups if f"cut_{kind}" in tree.name and (tree != cut) == inner and any(node.bl_idname == kind for node in tree.nodes))
        tree.nodes.remove(next(node for node in tree.nodes if node.bl_idname == kind))
        try:
            told = _ProgramReading().read(cut, [0, 1])
        except ptk.RigRefusal as refused:
            told = refused
        check(f"a program's tree with its {kind} taken out is refused, and why", isinstance(told, ptk.RigRefusal) and str(told), told)
    said = _ProgramReading().read(_ProgramTree().build(PROGRAMS["a loop that skips and stops"], "read_named"), [0, 1])
    names = {node.id for node in ast.walk(ast.parse(said)) if isinstance(node, ast.Name)}
    check("it keeps the program's own locals' names", {"s", "i"} <= names, sorted(names))
    # What a tree reads back as is the tree's to say, not the order its recipes were measured in.
    shared = _ProgramNodes.shared()
    kept = dict(shared._kept())
    text = PROGRAMS["whole numbers, vectors and the clock"]
    outs = ptk.RigProgram.outputs(text)
    group = _ProgramTree().build(text, "read_ordered")
    orders = {}
    for label, keys in (("sorted", sorted(kept)), ("reversed", sorted(kept, reverse=True))):
        shared._found = {key: kept[key] for key in keys}
        orders[label] = _ProgramReading().read(group, outs)
    shared._found = kept
    check("a tree reads back alike whatever order its recipes were measured in", orders["sorted"] == orders["reversed"], orders["reversed"][:300])
    check("and as the program it was built of", apart(text, orders["reversed"], outs, ptk.RigProgram.inputs(text)) <= 1e-5, orders["reversed"][:300])
    # A file opened where nothing was built yet has no recipes kept: each node is measured as it
    # is read. Measuring the form's whole grammar of every node took hours. Fixed: 2026-12-23
    shared._kinds = None
    for name in ("whole numbers, vectors and the clock", "turns"):
        kept_text, outs = PROGRAMS[name], ptk.RigProgram.outputs(PROGRAMS[name])
        shared._found = kept
        built = _ProgramTree().build(kept_text, "read_elsewhere")
        shared._found = {}
        reading = _ProgramReading()
        said = reading.read(built, outs)
        check(f"{name}: read back with no recipe kept", apart(kept_text, said, outs, ptk.RigProgram.inputs(kept_text)) <= 1e-5 and reading._measured and shared._kinds is None, said[:300])
    shared._found = kept
    outs = ptk.RigProgram.outputs(solver["program"])
    said = _ProgramReading().read(_ProgramTree().build(solver["program"], "read_articulated"), outs)
    worst = 0.0
    for case in solver["cases"]:
        got = ptk.RigProgram.run(said, {int(k): v for k, v in case["inputs"].items()}, float(case["frame"]), float(case["time"]))
        worst = ptk.RigVerify.worst([worst] + [abs(case["want"][str(k)] - got[k]) for k in outs])
    check("the articulated arm's solver reads back as one that agrees with Maya's own", worst <= 1e-4, f"worst {worst:.2e}; {len(said)} characters")
    measured = _ProgramNodes.grammar()
    check("the form's whole grammar is listed, to read a tree another build made", len(measured) > 100 and ("a + b", ("float", "float")) in measured, len(measured))
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
