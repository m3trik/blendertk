"""One of everything, both ways: each type of object, modifier and constraint Blender has, and
each type of transform and shape Maya has (``ptk.MaNodeTypes``). Whatever a scene holds, it is
converted: what the other application has is made, and what it draws that the other cannot is
named, its place kept.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_every_type.py

Added: 2026-12-21.
"""

import os
import re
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

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.node_utils._node_utils import NodeUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_every_type_")
D = bpy.data


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def add(name, data=None):
    obj = D.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = (len(D.objects), 0, 0)
    return obj


def cube(name):
    mesh = D.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], [], [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
    return add(name, mesh)


def words(prop):
    return [item.identifier for item in prop.enum_items]


def land(path):
    fresh()
    MayaSceneImport(log_level="ERROR").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)


try:
    # ---- each type of object, modifier and constraint of Blender ----------------------------------
    fresh()
    empty = {  # what each type of object holds, with nothing in it
        "MESH": lambda: D.meshes.new("x"), "CURVE": lambda: D.curves.new("x", "CURVE"), "SURFACE": lambda: D.curves.new("x", "SURFACE"),
        "FONT": lambda: D.curves.new("x", "FONT"), "META": lambda: D.metaballs.new("x"), "CURVES": lambda: D.hair_curves.new("x"),
        "POINTCLOUD": lambda: D.pointclouds.new("x"), "VOLUME": lambda: D.volumes.new("x"), "GREASEPENCIL": lambda: D.grease_pencils.new("x"),
        "ARMATURE": lambda: D.armatures.new("x"), "LATTICE": lambda: D.lattices.new("x"), "EMPTY": lambda: None,
        "LIGHT": lambda: D.lights.new("x", "POINT"), "LIGHT_PROBE": lambda: D.lightprobes.new("x", "SPHERE"),
        "CAMERA": lambda: D.cameras.new("x"), "SPEAKER": lambda: D.speakers.new("x"),
    }  # fmt: skip
    kinds = words(bpy.types.Object.bl_rna.properties["type"])
    check("every type of object Blender has is tried", set(kinds) == set(empty), set(kinds) ^ set(empty))
    made = [add(f"type_{kind}", empty[kind]()) for kind in kinds if kind in empty]
    for kind in words(bpy.types.Object.bl_rna.properties["empty_display_type"]):
        made.append(add(f"empty_{kind}"))
        made[-1].empty_display_type = kind
    for kind in words(bpy.types.Light.bl_rna.properties["type"]):
        made.append(add(f"light_{kind}", D.lights.new("x", kind)))
    for kind in words(bpy.types.Camera.bl_rna.properties["type"]):
        made.append(add(f"camera_{kind}", D.cameras.new("x")))
        made[-1].data.type = kind
    target = cube("target")
    tried = {"modifier": 0, "constraint": 0}
    for kind in words(bpy.types.Modifier.bl_rna.properties["type"]):
        obj = cube(f"modifier_{kind}")
        try:
            obj.modifiers.new("m", kind)
        except (RuntimeError, TypeError):
            pass  # no modifier of a mesh
        tried["modifier"] += len(obj.modifiers)
    for kind in words(bpy.types.Constraint.bl_rna.properties["type"]):
        obj = cube(f"constraint_{kind}")
        con = obj.constraints.new(kind)
        if hasattr(con, "target"):
            con.target = target
        tried["constraint"] += 1
    check("the modifiers and constraints are Blender's", tried["modifier"] > 40 and tried["constraint"] > 20, tried)
    names = [obj.name for obj in D.objects]
    path = MayaBridge().write_transfer(os.path.join(tmp, "blender.ma"))
    stating = MaStating(list(D.objects))
    stating.state()
    said = " ".join(stating.notices)
    check("what Maya draws nothing of is named", all(word in said for word in ("speaker", "light probe", "volume", "greasepencil", "pointcloud")), stating.notices)
    held = {ptk.MaText.given(node) for node in ptk.MaText.load(path).nodes.values()}
    check("each has a node in the file", set(names) <= held, sorted(set(names) - held))
    land(path)
    check("and comes back", set(names) <= {obj.name for obj in D.objects}, sorted(set(names) - {obj.name for obj in D.objects}))

    # ---- each type of transform and shape of Maya -------------------------------------------------
    types = ptk.MaNodeTypes.get()
    rows, expected = ['//Maya ASCII 2025 scene', 'requires maya "2025";', "currentUnit -l centimeter -a degree -t film;"], []
    for kind in sorted(types._types):
        its = types.kinds(kind)
        if not its & {"transform", "shape"} or its & {"constraint", "ikHandle", "ikEffector"} or kind == "fosterParent":
            continue  # what a rig is wired with stands for nothing alone, nor what holds the place of a lost reference
        expected.append(f"of_{kind}")
        rows.append(f'createNode {"transform" if "shape" in its else kind} -n "of_{kind}";')
        rows.append('\tsetAttr ".t" -type "double3" 1 2 3 ;')
        if "shape" in its:
            rows.append(f'createNode {kind} -n "of_{kind}Shape" -p "of_{kind}";')
    path = os.path.join(tmp, "maya.ma")
    with open(path, "w", encoding="utf-8") as file:
        file.write("\n".join(rows) + "\n")
    land(path)
    there = {obj.name for obj in D.objects} | {bone.name for arm in D.armatures for bone in arm.bones}
    world = "of_aiSkyDomeLight"  # the scene's World, no object
    check("each type of node Maya hangs in a scene lands", set(expected) - {world} <= there and D.worlds.get(world) is not None, sorted(set(expected) - there))
    text = ptk.MaText.load(MayaBridge().write_transfer(os.path.join(tmp, "back.ma")))
    back = {ptk.MaText.given(node): node.type for node in text.nodes.values()}
    lost = {name for name in expected if name not in back}
    check("and comes back", not lost, sorted(lost))
    turned = {name: back[name] for name in expected if name in back and "shape" not in types.kinds(name[3:]) and back[name] != name[3:]}
    check("a transform as the type it was", not turned, turned)

    # ---- the marks of a Blender node, as the mapping page tells them ----------------------------------
    with open(os.path.join(MONO, "pythontk", "docs", "reference", "formats", "scene_conversion.md"), encoding="utf-8") as file:
        rows = file.read().split("| On a Blender object, bone or World |", 1)[1].split("\n\n", 1)[0].splitlines()[2:]
    told = {word for row in rows for word in re.findall(r"`(\w+)`", row.split("|")[1])}
    check("the conversion page tells each mark of a Blender node", told == set(NodeUtils.TRANSFER_PROPS), told ^ set(NodeUtils.TRANSFER_PROPS))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
