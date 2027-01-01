"""Where a node stands is read as it stands by then, whatever was built since -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_places.py

Bug, fixed 2026-12-31: a record that reads where a node stands had it from before an earlier record moved it, where
nothing had the whole scene evaluated in between: a chain its IK had bent since, a node laid along the axes of a
surface. A mirrored limb landed with a helper it needs none of, and went home at 9.999998882412887 for 10.
"""

import ast
import gzip
import inspect
import os
import sys
import tempfile
import textwrap
import traceback
from unittest import mock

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

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    # ---- a place is read by the one door, or by who works it out for itself ----
    DOORS = {"_where_now", "_world", "_evaluate", "evaluate"}

    def beside(method):
        """The places *method* reads off an object or a bone, though it has nothing worked out."""
        nodes = list(ast.walk(ast.parse(textwrap.dedent(inspect.getsource(method)))))
        if DOORS & {node.func.attr for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}:
            return []
        reads = [node for node in nodes if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)]
        return [ast.unparse(node) for node in reads if node.attr == "matrix_world" or node.attr in ("matrix", "head", "tail") and "pose.bones" in ast.unparse(node)]

    methods = {name: held for cls in RigGraphBuilder.__mro__ if cls.__module__.startswith("blendertk") for name, held in vars(cls).items() if inspect.isfunction(held)}
    found = {name: reads for name, reads in ((name, beside(method)) for name, method in methods.items()) if reads}
    check("no method of the build reads a place nobody worked out", len(methods) > 100 and not found, found)

    # ---- what is read is worked out once what it stands by was built on, and not before ----
    def empty(name):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    bpy.ops.wm.read_factory_settings(use_empty=True)
    lead, follower, driven, beside_them = map(empty, ("lead", "follower", "driven", "beside_them"))
    con = follower.constraints.new("COPY_LOCATION")
    con.target = lead
    curve = driven.driver_add("location", 0)
    curve.driver.type = "SUM"
    curve.driver.variables.new().targets[0].id = follower
    curve.driver.variables[0].type = "TRANSFORMS"
    builder = RigGraphBuilder()
    builder._evaluate()

    def read(*objs):
        """``(how many of *objs* were worked out for it, where each stands along X)``."""
        with mock.patch.object(CoreUtils, "evaluate", side_effect=CoreUtils.evaluate) as evaluated:
            stand = [round(builder._world(obj).translation.x, 5) for obj in objs]
        return evaluated.call_count, stand

    check("nothing is worked out again where nothing was built", read(lead, follower, driven, beside_them) == (0, [0.0] * 4))
    for at in (1.0, 2.0, 3.0):
        builder._track("attrs", lead, {"location": tuple(lead.location)})
        lead.location.x = at
    check("what does not stand by what moved is not worked out", read(beside_them) == (0, [0.0]))
    several = read(follower, follower, driven)
    check("what does is, once however often that moved, through a constraint and a driver", several == (2, [3.0] * 3), several)
    con.influence = 0.5
    builder._track("constraint", follower, con)
    told = read(follower)
    con.influence = 0.0
    after = read(follower, follower)
    check("what is set after it was told is seen too", (told, after) == ((1, [1.5]), (1, [0.0, 0.0])), (told, after))

    # A solve turns the chain above the bone that holds it, which nothing of theirs says. (Bug, fixed 2026-12-31: the
    # first bone of a chain, asked which way it hangs for its handle's twist, stood as before it was bent.)
    chain = bpy.data.objects.new("chain", bpy.data.armatures.new("chain"))
    bpy.context.scene.collection.objects.link(chain)
    bpy.context.view_layer.objects.active = chain
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("first", "second", "third", "beside")):
        bone = chain.data.edit_bones.new(name)
        bone.head, bone.tail = (0.1 * (at % 2), 0.0, float(at)), (0.1 * (1 - at % 2), 0.0, at + 1.0)
        bone.parent, above = above if name != "beside" else None, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    lead.location = (2.0, 0.0, 1.0)
    builder._evaluate()

    def bones_read():
        """``(how often the armature was worked out for the first bone, and for one of no chain, how far the first is off)``."""
        counts = []
        for name in ("beside", "first"):
            with mock.patch.object(CoreUtils, "evaluate", side_effect=CoreUtils.evaluate) as evaluated:
                got = builder._world(chain, name).copy()
            counts.append(evaluated.call_count)
        bpy.context.view_layer.update()
        return counts, max(abs(a - b) for one, other in zip(got, chain.matrix_world @ chain.pose.bones["first"].matrix) for a, b in zip(one, other)) < 1e-5

    stood = [bones_read()]
    solve = chain.pose.bones["third"].constraints.new("IK")
    builder._track("constraint", chain.pose.bones["third"], solve)
    solve.target, solve.chain_count = lead, 3
    stood.append(bones_read())
    builder._track("attrs", lead, {"location": tuple(lead.location)})
    lead.location = (1.0, 0.0, 2.0)
    stood.append(bones_read())
    check("a bone is worked out for the solve further down its chain, and one of no chain is not", stood == [([0, 0], True), ([0, 1], True), ([0, 1], True)], stood)

    # ---- and what the door gives is where it stands ----
    late, reads, world, door = [], [], RigGraphBuilder._world, RigGraphBuilder._where_now

    def off(one, other):
        size = max(1.0, *(abs(value) for row in other for value in row))
        return max(abs(a - b) for row, truth in zip(one, other) for a, b in zip(row, truth)) > 1e-5 * size

    def held(name, obj, bone, got):
        """Hold *got*, read as where *obj* or its *bone* stands, against what Blender works out in a scene that writes nothing back."""
        reads.append(obj)
        with CoreUtils.scene_apart([obj]) as scene:
            told = obj.evaluated_get(scene.view_layers[0].depsgraph)
            truth = told.matrix_world @ told.pose.bones[bone].matrix if bone else told.matrix_world.copy()
        if off(got, truth):
            late.append((name, obj.name, bone))

    def read_world(self, obj, bone=None):
        got = world(self, obj, bone)
        held("_world", obj, bone, got)
        return got

    def read_door(self, obj, bone=None):
        got = door(self, obj, bone)
        held("_where_now", obj, bone, obj.matrix_world @ obj.pose.bones[bone].matrix if bone else obj.matrix_world)
        return got

    def land(name):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", f"{name}.ma.gz"), "rb") as packed, open(path, "wb") as plain:
            plain.write(packed.read())
        MayaSceneImport().import_scene(path)

    with tempfile.TemporaryDirectory(prefix="rig_places_") as folder:
        path = os.path.join(folder, "scene.ma")
        # Solves that bend a chain others hold on to, nodes laid by a surface that more is held to; none of them is late now.
        for scene in ("ma_facing", "ma_laid", "ma_laid_keyed", "ma_sizes", "ma_stretches", "ma_mirrored_limb", "ma_legs_sized"):
            del late[:], reads[:]
            with mock.patch.object(RigGraphBuilder, "_world", read_world), mock.patch.object(RigGraphBuilder, "_where_now", read_door):
                land(scene)
            check(f"{scene}: each place is read as it stands by then", len(reads) > 20 and not late, (len(reads), late[:6]))
        # ---- so the limb lands as it would with all of the scene worked out for each read ----
        land("ma_mirrored_limb")
        landed = sorted(obj.name for obj in bpy.context.scene.objects)
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        with open(path, encoding="utf-8") as said:
            home = said.read()
        stood = [line.split("double3")[1] for line in home.splitlines() if '".t" -type "double3" 2 ' in line]
        check("the mirrored limb goes home where it stood", stood == ['" 2 10 0;'] * 5, stood)

        def read_all(self, obj, bone=None):
            bpy.context.view_layer.update()
            self._known.worked_out()
            return world(self, obj, bone)

        with mock.patch.object(RigGraphBuilder, "_world", read_all):
            land("ma_mirrored_limb")
        whole = sorted(obj.name for obj in bpy.context.scene.objects)
        check("and lands of no more than it is made of", landed == whole, (len(landed), len(whole), sorted(set(landed) ^ set(whole))))
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
