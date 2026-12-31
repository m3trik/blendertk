# coding=utf-8
"""The node groups a matrix tree is made with, known by what they compute: the *Aim Matrix*
held to what Maya's ``aimMatrix`` gave (``pythontk/tests/fixtures/ma_measured.json.gz``), the
*Blend Matrix* and its *Split Matrix* to ``ptk.MaMatrix.parts``, which is Maya's, and the *Mix
Space*, the *Mix Size* and the *Seen Space* to how Maya's constraints mix several turns and sizes
and see each (``ptk.MaEval``, held to Maya in ``pythontk/tests/test_ma_mixes.py``).

Run: blender -b --factory-startup --python blendertk/tests/test_matrix_groups.py
"""

import gzip
import itertools
import json
import math
import os
import random
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


try:
    import bpy
    import mathutils
    import numpy as np

    import pythontk as ptk

    from blendertk.rig_utils._aim_matrix import AIM_MATRIX, AIM_SPACE
    from blendertk.rig_utils._blend_matrix import ADD_MATRIX, BLEND_MATRIX, DECOMPOSE_MATRIX, MIX_SIZE, MIX_SPACE, SEEN_SPACE, SPELL_TURN, SPLIT_MATRIX, SPLIT_PLACE

    IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    #: Maya's plugs of the group's sockets, and its enum's items.
    MATRICES = {"Matrix": "inputMatrix", "Target": "primaryTargetMatrix", "Up Target": "secondaryTargetMatrix", "Pre Space": "preSpaceMatrix", "Post Space": "postSpaceMatrix"}
    VALUES = {"On": ("enable", True), "Weight": ("envelope", 1.0), "Axis": ("primaryInputAxis", (1, 0, 0)), "Vector": ("primaryTargetVector", (0, 0, 0)), "Up Axis": ("secondaryInputAxis", (0, 1, 0)), "Up Vector": ("secondaryTargetVector", (0, 0, 0))}
    MENUS = {"Mode": ("primaryMode", 1, ("Lock Axis", "Aim", "Align")), "Up Mode": ("secondaryMode", 0, ("None", "Aim", "Align"))}

    class Held:
        """A point that holds each matrix a node of the group *table* gives, of constants."""

        def __init__(self, table):
            self.tree = bpy.data.node_groups.new("held", "GeometryNodeTree")
            self.tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
            leave, point = (self.tree.nodes.new(kind) for kind in ("NodeGroupOutput", "GeometryNodePoints"))
            point.inputs["Count"].default_value = 1
            self.node = self.tree.nodes.new("GeometryNodeGroup")
            self.node.node_tree, last = table.tree(), point.outputs[0]
            for name, kind, _feed in table.GIVES:
                store = self.tree.nodes.new("GeometryNodeStoreNamedAttribute")
                store.data_type = {"NodeSocketMatrix": "FLOAT4X4", "NodeSocketRotation": "QUATERNION", "NodeSocketVector": "FLOAT_VECTOR", "NodeSocketFloat": "FLOAT"}[kind]
                store.domain, store.inputs["Name"].default_value = "POINT", name
                self.tree.links.new(last, store.inputs["Geometry"])
                self.tree.links.new(self.node.outputs[name], store.inputs["Value"])
                last = store.outputs[0]
            self.tree.links.new(last, leave.inputs[0])
            self.given = {}
            for name, kind, _word, _unset in table.SOCKETS:
                if kind in ("NodeSocketMatrix", "NodeSocketRotation"):
                    self.given[name] = self.tree.nodes.new("FunctionNodeCombineMatrix" if kind == "NodeSocketMatrix" else "FunctionNodeQuaternionToRotation")
                    self.tree.links.new(self.given[name].outputs[0], self.node.inputs[name])
            self.obj = bpy.data.objects.new("held", bpy.data.meshes.new("held"))
            bpy.context.collection.objects.link(self.obj)
            self.obj.modifiers.new("held", "NODES").node_group = self.tree

        def feed(self, name, rows):
            """Give the matrix input *name* the 16 numbers *rows*, by Maya's rows, or the turn *name*
            the quaternion they are, w first."""
            for cell, value in zip(self.given[name].inputs, rows):
                cell.default_value = value

        def gives(self, name="Matrix"):
            """What the output *name* gives now: a matrix by Maya's rows."""
            held = self.obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()  # what the points live in
            now = held.pointcloud.attributes[name].data[0]
            if hasattr(now, "vector"):
                return list(now.vector)
            if name == "Matrix":
                return [now.value[row][column] for column in range(4) for row in range(4)]
            return list(now.value) if hasattr(now.value, "__len__") else now.value

    for table in (AIM_MATRIX, AIM_SPACE, BLEND_MATRIX, SPLIT_MATRIX, SPLIT_PLACE, DECOMPOSE_MATRIX, ADD_MATRIX, SPELL_TURN, SEEN_SPACE, MIX_SPACE, MIX_SIZE):
        group = table.tree()
        check(f"{table.NAME} is made once, and found again", table.tree() == group and len([g for g in bpy.data.node_groups if table.is_one(g)]) == 1)
        group.name = "renamed"
        check(f"{table.NAME} is known by what it computes, not by its name", table.is_one(group) and table.tree() == group)
        check(f"{table.NAME}'s nodes stand apart", len({tuple(node.location) for node in group.nodes}) == len(group.nodes))

    # ---- the aim ----
    held = Held(AIM_MATRIX)
    aim = held.node
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_measured.json.gz"), "rt", encoding="utf-8") as measured:
        rows = json.load(measured)["aims"]
    # a way nearly straight back is one straight back (``MaEval``): it is turned over the same way round
    over = [row for row in rows if "envelope" in row[0] and row[0].get("primaryTargetVector") == [-v for v in row[0]["primaryInputAxis"]]]
    rows += [({**plugs, "primaryTargetVector": [v + near * (at == i) for i, v in enumerate(plugs["primaryTargetVector"])]}, gives) for plugs, gives in over for near in (3e-6, -7e-6) for at in range(3)]
    off = []
    for plugs, gives in rows:
        for socket, plug in MATRICES.items():
            held.feed(socket, plugs.get(plug, IDENTITY))
        for socket, (plug, unsaid) in VALUES.items():
            aim.inputs[socket].default_value = plugs.get(plug, unsaid)
        for socket, (plug, unsaid, items) in MENUS.items():
            aim.inputs[socket].default_value = items[plugs.get(plug, unsaid)]
        by = max(abs(a - b) for a, b in zip(held.gives(), gives))
        if by > 2e-4:
            off.append((round(by, 5), plugs))
    check(f"each of {len(rows)} aims turns as Maya's does", len(over) > 30 and not off, (len(off), off[:3]))

    # ---- a matrix's parts, and two of them blended ----
    dice, parts, two, both = random.Random(7), Held(SPLIT_MATRIX), Held(BLEND_MATRIX), Held(ADD_MATRIX)
    taken = Held(DECOMPOSE_MATRIX)

    def some():
        """A matrix of any place, turn, shear and size, one axis in three or all of it mirrored."""
        size = [dice.uniform(0.3, 2.5) * dice.choice((1, 1, -1)) for _ in range(3)]
        shear = [dice.uniform(-1.2, 1.2) for _ in range(3)] if dice.random() < 0.8 else [0.0] * 3
        turn = ptk.MaMatrix.rotation([dice.uniform(-3, 3) for _ in range(3)], 0)
        return ptk.MaMatrix.product(ptk.MaMatrix.scaling(size), ptk.MaMatrix.shearing(shear), turn, ptk.MaMatrix.translation([dice.uniform(-9, 9) for _ in range(3)]))

    split, blended, added, apart = [], [], [], []
    for _ in range(80):
        one, other = some(), some()
        taken.feed("Matrix", one)
        scale, shear, turn, move = ptk.MaMatrix.upright(one)
        now = {name: taken.gives(name) for name in ("Translation", "Scale", "Shear", "Rotation")}
        off = [max(abs(a - b) for a, b in zip(now[name], given)) for name, given in (("Translation", move), ("Scale", scale), ("Shear", shear))]
        x, y, z, w = ptk.MaMatrix.quaternion(turn)
        off.append(1.0 - abs(sum(a * b for a, b in zip(now["Rotation"], (w, x, y, z)))))
        if max(off) > 2e-4:
            apart.append((off, one))
        parts.feed("Matrix", one)
        scale, shear, turn, move = ptk.MaMatrix.parts(one)
        now = {name: parts.gives(name) for name in ("Translation", "Scale", "Shear", "Rotation")}
        x, y, z, w = now["Rotation"][1:] + now["Rotation"][:1]
        said = [x, y, z, w]
        want = ptk.MaMatrix.quaternion(turn)
        off = [max(abs(a - b) for a, b in zip(now[name], given)) for name, given in (("Translation", move), ("Scale", scale), ("Shear", shear))]
        off.append(1.0 - abs(sum(a * b for a, b in zip(said, want))))
        if max(off) > 2e-4:
            split.append((off, one))
        by = [dice.choice((0.0, 1.0, dice.random())) for _ in range(5)]
        two.feed("Matrix", one)
        two.feed("Toward", other)
        for name, value in zip(("Weight", "Scale", "Shear", "Rotate", "Translate"), by):
            two.node.inputs[name].default_value = value
        gives = ptk.MaEval._toward(one, other, [by[0] * share for share in by[1:]])
        far = max(abs(a - b) for a, b in zip(two.gives(), gives))
        if far > 5e-4:
            blended.append((round(far, 5), by, one, other))
        both.feed("Matrix", one)
        both.feed("Other", other)
        both.node.inputs["Weight"].default_value, both.node.inputs["Other Weight"].default_value = by[:2]
        gives = [by[0] * a + by[1] * b for a, b in zip(one, other)]
        far = max(abs(a - b) for at, (a, b) in enumerate(zip(both.gives(), gives)) if at != 15)  # a place's last is 1
        if far > 5e-5:
            added.append((round(far, 5), by[:2]))
    # Bug, fixed 2026-12-29: a matrix with no size along an axis was turned any way, a half turn off where that is
    # its x. Maya's nodes read one by its angles; where a node stands by one, its other axes say how that is turned.
    placed, flat = Held(SPLIT_PLACE), {name: [] for name in ("read", "taken apart", "blended", "a node's")}
    quaternion = lambda turn: [turn[at] for at in (3, 0, 1, 2)]  # noqa: E731
    turned = lambda one, other: 1.0 - abs(sum(a * b for a, b in zip(one, other)))  # noqa: E731
    for size in ((0, 1, 1), (2, 0, 1), (1, 3, 0), (0, 0, 2), (0, 1, 0), (3, 0, 0), (0, 0, 0)):
        for angles in ((0, 0, 0), (0, 0, 40), (33, 21, 47), (33, -60, 147), (-100, 70, 20), (0, 180, 0), (0, 90, 0)):
            for shear in ((0, 0, 0), (0.3, -0.5, 0.7)):
                turn = ptk.MaMatrix.rotation([math.radians(angle) for angle in angles])
                one = ptk.MaMatrix.product(ptk.MaMatrix.scaling(size), ptk.MaMatrix.shearing(shear), turn, ptk.MaMatrix.translation((1, 2, 3)))
                one = [float(np.float32(round(value, 7) + 0.0)) for value in one]
                sizes, shears, turns, _move = ptk.MaMatrix.parts(one)
                for held in (parts, placed, taken):
                    held.feed("Matrix", one)
                level = [abs(angle) for angle in angles] not in ([0, 180, 0], [0, 90, 0])  # there the last digit of each tells which way
                if level:
                    flat["read"].append((turned(parts.gives("Rotation"), quaternion(ptk.MaMatrix.quaternion(turns))), size, angles, shear))
                    flat["taken apart"].append((turned(taken.gives("Rotation"), quaternion(ptk.MaMatrix.quaternion(turns))), size, angles, shear))
                if level and abs(ptk.MaMatrix.quaternion(turns)[3]) > 1e-6:  # no half turn has a shorter way
                    two.feed("Matrix", IDENTITY)
                    two.feed("Toward", one)
                    for name in ("Weight", "Scale", "Shear", "Rotate", "Translate"):
                        two.node.inputs[name].default_value = 0.5 if name == "Weight" else 1.0
                    flat["blended"].append((max(abs(a - b) for a, b in zip(two.gives(), ptk.MaEval._toward(IDENTITY, one, [0.5] * 4))), size, angles, shear))
                (their_sizes,), (their_shears,), (stands,) = ptk.MaMatrix.parts_each(np.reshape(one, (1, 4, 4))[:, :3, :3])
                whole = np.eye(4)
                whole[:3, :3] = stands
                far = [turned(placed.gives("Rotation"), quaternion(ptk.MaMatrix.quaternion(whole.ravel().tolist())))]
                far += [np.abs(np.subtract(held.gives(name), want)).max() for held in (placed, parts) for name, want in (("Scale", their_sizes), ("Shear", their_shears))]
                if size.count(0) == 1 and shear == (0, 0, 0):
                    far.append(np.abs(stands - np.reshape(turn, (4, 4))[:3, :3]).max())
                flat["a node's"].append((float(max(far)), size, angles, shear))
    for name, rows in flat.items():
        off = [row for row in rows if row[0] > 2e-4]
        check(f"a matrix with no size along an axis is {name} as it is in Maya" if name != "a node's" else "and of a node's place, its turn is the one that node has", len(rows) > 60 and not off, (len(off), off[:4]))
    check("a matrix is parted as Maya parts it, sheared and mirrored", not split, (len(split), split[:1]))
    check("one is taken apart as Maya's decomposeMatrix does, a mirrored one told by its z alone", not apart, (len(apart), apart[:1]))
    check("two are blended as Maya blends them, each part by its share", not blended, (len(blended), blended[:1]))

    check("two are added as they are weighed", not added, (len(added), added[:1]))

    # ---- the spaces of a constraint mixed, one after another ----
    M, mix, spell = ptk.MaMatrix, Held(MIX_SPACE), Held(SPELL_TURN)
    wxyz, mixed, spelled = lambda q: (q[3], *q[:3]), {way: [] for way in MIX_SPACE.ITEMS}, []

    def mean(spaces, way):
        """``(place, turn)`` of *spaces*, each its world, the offset held in it, the side it is on
        and its weight, as Maya mixes them: its *average* the sum of the quaternions."""
        total = sum(weight for *_space, weight in spaces)
        place = [sum(weight / total * M.point(offset[12:15], world)[at] for world, offset, _side, weight in spaces) for at in range(3)]
        on = [(side, weight) for _world, _offset, side, weight in spaces if weight]
        if way == "average":
            return place, M.from_quaternion([sum(weight * side[at] for side, weight in on) for at in range(4)])
        turn = on[0][0]
        for side, weight in on[1:]:
            turn = M.slerp(turn, side, weight / total, far=way == "longest")
        return place, M.from_quaternion(turn)

    def given(spaces, way, canceled=(1.0, 0.0, 0.0, 0.0)):
        """``(place, turn)`` a row of *Mix Space* gives of *spaces*."""
        place, turn, so_far = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), 0.0
        mix.node.inputs["Way"].default_value = MIX_SPACE.ITEMS[way]
        mix.node.inputs["Total"].default_value = sum(weight for *_space, weight in spaces)
        mix.feed("Canceled", canceled)
        for world, offset, side, weight in spaces:
            mix.feed("Space", world)
            mix.feed("Offset", offset)
            mix.feed("Side", wxyz(side))
            mix.feed("Turn", turn)
            mix.node.inputs["Place"].default_value, mix.node.inputs["Mixed"].default_value = place, so_far
            mix.node.inputs["Weight"].default_value = weight
            place, turn, so_far = (mix.gives(name) for name in ("Place", "Turn", "Mixed"))
        return place, M.from_quaternion([*turn[1:], turn[0]])

    def space(angles, weight=1.0, offset=(0.0, 0.0, 0.0)):
        size = [dice.uniform(0.4, 2.0) for _ in range(3)] if dice.random() < 0.3 else [1.0] * 3
        place, held = ([dice.uniform(-5, 5) for _ in range(3)] for _ in range(2))
        world = M.product(M.scaling(size), M.rotation(angles), M.translation(place))
        return world, M.mul(M.rotation(offset), M.translation(held)), M.turned_by(M.spun(offset), M.spun(angles)), weight

    for case in range(20):
        spaces = [space([dice.uniform(-6, 6) for _ in range(3)], dice.choice((0.0, 0.3, 1.0, dice.uniform(0.05, 2))), [dice.uniform(-3, 3) for _ in range(3)]) for _ in range(dice.choice((2, 3, 5)))]
        if not any(weight for *_space, weight in spaces):
            continue
        for way in mixed:
            (place, turn), (at, turned) = mean(spaces, way), given(spaces, way)
            far = max(abs(a - b) for a, b in zip((*place, *turn), (*at, *turned)))
            if far > 5e-5:
                mixed[way].append((round(far, 5), spaces))
        frame = some()
        x, y, z, w = M.spun(M.euler(M.parts(frame)[2]))
        spell.feed("Matrix", frame)
        if max(abs(a - b) for a, b in zip(spell.gives("Rotation"), (w, x, y, z))) > 1e-4:
            spelled.append(frame)
    for way, off in mixed.items():
        check(f"turns stood any way at all are mixed as Maya mixes them: {way}", not off, (len(off), off[:1]))
    # Bug, fixed 2026-12-30: a weight below none, as a tangent plays one past its keys, was none, and what the
    # first of a row takes of one above all was past it: up to 42 degrees off, Shortest and Longest.
    past = {way: [] for way in mixed}
    for case in range(20):
        weights = [dice.uniform(-0.4, -0.02), *(dice.uniform(0.6, 1.4) for _ in range(dice.choice((1, 2))))]
        dice.shuffle(weights)
        spaces = [space([dice.uniform(-3, 3) for _ in range(3)], weight) for weight in weights]
        for way in past:
            (place, turn), (at, turned) = mean(spaces, way), given(spaces, way)
            far = max(abs(a - b) for a, b in zip((*place, *turn), (*at, *turned)))
            if far > 5e-5:
                past[way].append((round(far, 5), weights))
    for way, off in past.items():
        check(f"and by weights past none and all of it: {way}", not off, (len(off), off[:1]))
    check("a frame's turn is spelled by its angles", not spelled, (len(spelled), spelled[:1]))
    turned = [[0.0, math.radians(angle), 0.0] for angle in (30.0, 390.0)]  # one turn, spelled a whole turn apart
    still = M.spun([0.4, 0.0, 0.0])
    _place, turn = given([space(angles) for angles in turned], "average", wxyz(still))
    off = max(abs(a - b) for a, b in zip(turn, M.from_quaternion(still)))
    check("two that cancel are turned as is said", off < 1e-5, off)

    # ---- a space, as the frame its node hangs in sees it ----
    seen, wrong = Held(SEEN_SPACE), []
    for _ in range(60):
        above, within, between = some(), some(), some()
        size = [dice.uniform(0.4, 2.0) * dice.choice((1, 1, -1)) for _ in range(3)]
        turned, spun = (M.mul(M.scaling(by), M.rotation([dice.uniform(-3, 3) for _ in range(3)])) for by in (size, (1, 1, 1)))
        moved, offset = (M.translation([dice.uniform(-5, 5) for _ in range(3)]) for _ in range(2))
        offset = M.mul(spun, offset)
        aside = M.scaling([1.0 / dice.uniform(0.4, 2.0) for _ in range(3)] if dice.random() < 0.5 else [1.0] * 3)  # the parent's size a joint sets aside
        own = M.mul(turned, moved)
        for name, rows in (("Space", M.product(turned, aside, moved, above)), ("Offset", offset), ("Above", above), ("Under", M.mul(aside, above)), ("Within", within), ("Between", between)):
            seen.feed(name, rows)
        seen.node.inputs["Sign"].default_value = sign = [math.copysign(1.0, by) for by in size]
        turn = M.product(M.parts(offset)[2], M.parts(M.mul(M.scaling(sign), own))[2], M.parts(M.mul(above, M.inverse(between)))[2])
        place = M.point(offset[12:15], M.product(turned, aside, aside, moved, above, M.inverse(within)))  # taken off twice, as Maya does
        far = max(abs(a - b) for at, (a, b) in enumerate(zip(seen.gives(), [*turn[:12], *place, 1.0])) if at % 4 != 3)
        if far > 1e-3:
            wrong.append((round(far, 5), size))
    check("a space is seen as a constraint of Maya's sees it, whatever sizes either side", not wrong, (len(wrong), wrong[:2]))

    # Bug, fixed 2026-12-29: the turn of an offset a hair from a quarter turn about its Y was read as three angles,
    # of what rounding left there: up to 1.6 degrees off. One put together of a turn, as a driven one is.
    own, off = M.rotation([0.3, 0.2, 0.1]), {"mixed": 0.0, "seen": 0.0}
    for name in ("Above", "Under", "Within", "Between"):
        seen.feed(name, M.IDENTITY)
    seen.feed("Space", own)
    seen.node.inputs["Sign"].default_value = (1.0, 1.0, 1.0)
    for x, z, by in itertools.product((0.1, 0.7, 1.2), (0.0, 0.4, 0.8), (2e-4, 5e-4, 1e-3, 3e-3)):
        angles = [x, math.radians(90.0 - by), z]
        offset = [float(cell) for row in mathutils.Euler(angles).to_quaternion().to_matrix().transposed().to_4x4() for cell in row]
        seen.feed("Offset", offset)
        turns = {"mixed": given([(own, offset, M.turned_by(M.spun(angles), M.spun([0.3, 0.2, 0.1])), 1.0)], "average")[1], "seen": seen.gives()}
        for name, turn in turns.items():
            off[name] = max(off[name], *(abs(a - b) for at, (a, b) in enumerate(zip(turn[:12], M.mul(offset, own))) if at % 4 != 3))
    check("an offset turned a hair from a quarter turn is held as it is", max(off.values()) < 1e-5, off)

    # ---- the sizes of a constraint mixed, one after another ----
    sized, wrong = Held(MIX_SIZE), []
    lengths = lambda frame: [abs(by) for by in M.parts(frame)[0]]  # noqa: E731
    for _ in range(60):
        start, within, now, want = [dice.uniform(0.4, 2.0) for _ in range(3)], some(), None, None
        for _space in range(dice.choice((1, 2, 3))):
            above, weight = some(), dice.choice((0.0, 1.0, dice.uniform(-0.5, 2.0)))
            own = M.product(M.scaling([dice.uniform(0.4, 2.0) for _ in range(3)]), M.rotation([dice.uniform(-3, 3) for _ in range(3)]), M.translation([dice.uniform(-5, 5) for _ in range(3)]))
            for name, rows in (("Space", M.mul(own, above)), ("Under", above), ("Above", above), ("Within", within)):
                sized.feed(name, rows)
            sized.node.inputs["Size"].default_value, sized.node.inputs["Weight"].default_value = now or start, weight
            now = sized.gives("Size")
            want = [size * (a * b * c) ** weight for size, a, b, c in zip(want or start, lengths(own), lengths(above), lengths(M.inverse(within)))]
        far = max(abs(a / b - 1.0) for a, b in zip(now, want))
        if far > 1e-3:
            wrong.append((round(far, 5), now, want))
    check("sizes are mixed as a scale constraint of Maya's mixes them, whatever either hangs in", not wrong, (len(wrong), wrong[:2]))

    # ---- an aim, as the frame its node hangs in sees it ----
    faced, wrong = Held(AIM_SPACE), []
    for _ in range(60):
        within, above, target, up = some(), some(), some(), some()
        place, vector, axis, up_axis = ([dice.uniform(-5, 5) for _ in range(3)] for _ in range(4))
        offset, mode = M.rotation([dice.uniform(-3, 3) for _ in range(3)]), dice.choice(("None", "Toward", "Along"))
        x, y, z, w = M.quaternion(offset)
        for name, rows in (("Within", within), ("Above", above), ("Place", M.translation(place)), ("Target", target), ("Up Object", up), ("Offset", (w, x, y, z))):
            faced.feed(name, rows)
        for name, value in (("Axis", axis), ("Up Axis", up_axis), ("Up Vector", vector), ("Up Mode", mode)):
            faced.node.inputs[name].default_value = value
        way = M.vector([a - b for a, b in zip(target[12:15], place)], M.inverse(within))
        lifts = [a - b for a, b in zip(up[12:15], place)] if mode == "Toward" else M.vector(vector, up)
        turn = M.between(axis, way) if mode == "None" else M.aimed(axis, up_axis, way, [M.dot(lifts, above[row : row + 3]) for row in (0, 4, 8)])
        want = [*M.mul(offset, turn)[:12], *M.point(place, M.inverse(within)), 1.0]
        far = max(abs(a - b) for at, (a, b) in enumerate(zip(faced.gives(), want)) if at % 4 != 3)
        if far > 1e-3:
            wrong.append((round(far, 5), mode))
    check("an aim is told as a constraint of Maya's tells it, whatever sizes what its node hangs in", not wrong, (len(wrong), wrong[:3]))
    # near where its up says nothing, an own axis of it straight along one of the frame's: no angle told there is exact
    wrong = []
    for name in ("Within", "Above", "Place", "Up Object"):
        faced.feed(name, M.IDENTITY)
    faced.feed("Offset", (1.0, 0.0, 0.0, 0.0))
    for axis, up_axis in (((0, 0, -1), (0, 1, 0)), ((1, 0, 0), (0, 1, 0)), ((0, 1, 0), (0, 0, 1))):
        for name, value in (("Axis", axis), ("Up Axis", up_axis), ("Up Vector", (0, 1, 0)), ("Up Mode", "Along")):
            faced.node.inputs[name].default_value = value
        for at in range(1, 40):
            for way in ((at * 0.0043, -5.0, 0.0), (0.0, 5.0, at * -0.0043)):
                faced.feed("Target", M.translation(way))
                far = max(abs(a - b) for a, b in zip(faced.gives()[:12], M.aimed(axis, up_axis, way, (0, 1, 0))))
                if far > 1e-4:
                    wrong.append((round(far, 5), axis, way))
    check("and near the way its up is, to a hundredth of a degree", not wrong, (len(wrong), sorted(wrong)[-2:]))

    # ---- known no more ----
    group = AIM_MATRIX.tree()
    group.links.remove(next(link for link in group.links if link.to_node.bl_idname == "FunctionNodeAxisAngleToRotation"))
    check("one that computes something else is no aim", not AIM_MATRIX.is_one(group))
    blend = BLEND_MATRIX.tree()
    SPLIT_PLACE.tree().nodes["Sign"].inputs[1].default_value = -1.0
    check("nor is a blend one whose split does", not BLEND_MATRIX.is_one(blend))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
