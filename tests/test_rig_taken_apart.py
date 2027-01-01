# coding=utf-8
"""A rig that landed, read after a person took one part out of it: a helper, a constraint, its target,
a driver or what it reads, a node or a link of a tree. The reader either says what is left or says by
name why it cannot (``ptk.RigRefusal``); a fault of its own costs all its owner holds, and shows here,
where one is raised (``ptk.Containment.strict``).

Each scene is a fixture real Maya wrote (``pythontk/tests/fixtures``). Of every kind of part
:data:`SPREAD` are taken, one at a time, the same ones in each run, and those :data:`KNOWN` names, each
of which the reader once met with a fault.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_taken_apart.py [-- <scene> ...]
"""

import collections
import gzip
import hashlib
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")

SPREAD = 3
KNOWN = {
    # A program's tree whose Store node, or one axis of what it stores, is gone.
    "ma_long_networks": ("node on11.solve Store Named Attribute", "node on11.solve Index Switch"),
    # A matrix tree with a link out, one whose constant is, and one that reads what is gone.
    "ma_sheared_places": ("link on_tip_MM Combine Matrix.003.Matrix Multiply Matrices.Matrix", "node on_tip_MM Combine Matrix.004", "object tip.frame"),
    # The up object of a chain's joint, and the aim that goes by it.
    "ma_spline_twist": ("object ri4_j0.up", "target ri6 ri6_j3 ri6_ik.001"),
    # What measures how far a bent chain's goal stands.
    "ma_folds": ("object mid3_j0.pole_start",),
    # A path with no curve, under the stand of what rides it.
    "ma_paths": ("target bone.path  Follow Path",),
    # The armature that holds what a curve's skin is weighted to.
    "ma_clusters": ("object spine.influences",),
    # What puts the stand of a curve's place there: gone, or with nothing to go by.
    "ma_curve_points_found": ("target own_poci1  own_poci1", "constraint own_poci1  own_poci1"),
}
lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_taken_apart_")
try:
    import bpy

    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    def parts():
        """``{what a person could take out, its kind first: what takes it}`` of the scene."""
        found = {}
        for obj in bpy.data.objects:
            if obj.get("rig_graph"):
                found[f"object {obj.name}"] = lambda o=obj: bpy.data.objects.remove(o)
            for tree in (m.node_group for m in obj.modifiers if m.type == "NODES" and m.node_group is not None):
                for held in (tree, *(node.node_tree for node in tree.nodes if getattr(node, "node_tree", None))):
                    for node in held.nodes:
                        found[f"node {held.name} {node.name}"] = lambda t=held, n=node: t.nodes.remove(n)
                    for link in held.links:
                        ends = f"{link.from_node.name}.{link.from_socket.identifier} {link.to_node.name}.{link.to_socket.identifier}"
                        found[f"link {held.name} {ends}"] = lambda t=held, one=link: t.links.remove(one)
            for bone, owner in (("", obj), *(obj.pose.bones.items() if obj.pose else ())):
                for con in owner.constraints:
                    found[f"constraint {obj.name} {bone} {con.name}"] = lambda o=owner, c=con: o.constraints.remove(c)
                    if getattr(con, "target", None) is not None:
                        found[f"target {obj.name} {bone} {con.name}"] = lambda c=con: setattr(c, "target", None)
                    if getattr(con, "targets", None):
                        found[f"targets {obj.name} {bone} {con.name}"] = lambda c=con: c.targets.clear()
            for fc in obj.animation_data.drivers if obj.animation_data else ():
                said = f"{obj.name} {fc.data_path} {fc.array_index}"
                found[f"driver {said}"] = lambda o=obj, f=fc: o.animation_data.drivers.remove(f)
                for var in fc.driver.variables:
                    found[f"read {said} {var.name}"] = lambda v=var: setattr(v.targets[0], "id", None)
        return found

    def settle():
        """The scene evaluated anew. A driver taken out by its data stays in what Blender evaluates by,
        freed, until something of the scene is linked: Blender's own commands say so themselves."""
        told = bpy.data.objects.new("told", None)
        bpy.context.scene.collection.objects.link(told)
        bpy.context.view_layer.update()
        bpy.data.objects.remove(told)

    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else list(KNOWN)
    for scene in asked:
        sent, landed = os.path.join(tmp, f"{scene}.ma"), os.path.join(tmp, f"{scene}.blend")
        with gzip.open(os.path.join(FIXTURES, f"{scene}.ma.gz"), "rb") as packed, open(sent, "wb") as plain:
            shutil.copyfileobj(packed, plain)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(sent)
        bpy.ops.wm.save_as_mainfile(filepath=landed)
        kinds = collections.defaultdict(list)
        for said in parts():
            kinds[said.split(" ", 1)[0]].append(said)
        known = [said for said in KNOWN.get(scene, ()) if any(said in held for held in kinds.values())]
        check(f"{scene}: what once met a fault is there to take", known == list(KNOWN.get(scene, ())), set(KNOWN.get(scene, ())) - set(known))
        spread = [said for held in kinds.values() for said in sorted(held, key=lambda said: hashlib.sha256(said.encode()).hexdigest())[:SPREAD]]
        met = {}
        for said in dict.fromkeys((*known, *spread)):
            bpy.ops.wm.open_mainfile(filepath=landed)
            parts()[said]()
            settle()
            try:
                RigGraphExtractor().extract()
            except Exception as error:  # noqa: BLE001 -- the fault looked for
                where = traceback.extract_tb(error.__traceback__)[-1]
                met[said] = f"{type(error).__name__}: {error} ({os.path.basename(where.filename)}:{where.lineno})"
        check(f"{scene}: with any one part taken out it is read, or refused by name", not met, met)
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if lines and passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
