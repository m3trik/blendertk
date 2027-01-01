# coding=utf-8
"""Each constraint Maya has none of, worked out as a file says it (``StackProgram``) and held
against Blender's own solve: chance settings, spaces, strengths and places, on objects and
bones, one constraint or two in a row, under parents of any even size; and each space a bone
is read in where it takes only part of what its parent does.

Run: blender -b --factory-startup --python blendertk/tests/test_constraint_stacks.py
A longer run: ``-- <trials a type> [<TYPE> ...]``.
"""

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
    import pythontk as ptk
    from mathutils import Euler, Matrix, Vector

    from blendertk.rig_utils._rig_graph_stacks import StackProgram
    from blendertk.rig_utils._rig_utils import RigUtils

    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    TRIALS = next((int(word) for word in asked if word.isdigit()), 24)
    # A Follow Path reads where its path stands, a node the scene has none of: test_path_trip holds it.
    KINDS = [word for word in asked if not word.isdigit()] or [kind for kind in StackProgram.SOLVES if kind != "FOLLOW_PATH"]
    #: How near the program's numbers are to Blender's single precision, over places a few units out.
    NEAR = 2e-3
    #: What no chance value is given: what a program is told beside the settings, or leaves alone.
    LEFT = {"influence", "mute", "enabled", "name", "active", "show_expanded", "owner_space", "target_space", "is_valid", "type",
            "is_proxy_local", "is_override_data", "error_location", "error_rotation", "set_inverse_pending"}  # fmt: skip
    chance = random.Random(5)
    #: What a bone takes of its parent, by chance: its own, so the settings above stay what they were.
    taking = random.Random(7)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, layer = bpy.context.scene, bpy.context.view_layer

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.parent = parent
        if parent:
            obj.matrix_parent_inverse = Matrix.LocRotScale(Vector((0.3, -0.2, 0.5)), Euler((0.2, 0.4, -0.3)), None)
        return obj

    over, above = empty("over"), empty("above")
    under, free = empty("under", over), empty("free")
    ridden, lead, space = empty("ridden", above), empty("lead"), empty("space")
    data = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", data)
    scene.collection.objects.link(rig)
    layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for at, (head, tail, roll) in enumerate((((0, 0, 0), (0, 1, 0.3), 0.2), ((0, 1.2, 0.3), (0.5, 2, 1), -0.7), ((0.5, 2, 1), (1, 2.5, 2), 1.1), ((2, 0, 0), (2.5, 1, 0), 0.4))):
        bone = data.edit_bones.new(f"b{at}")
        bone.head, bone.tail, bone.roll = head, tail, roll
        if at in (1, 2):
            bone.parent = data.edit_bones[f"b{at - 1}"]
    bpy.ops.object.mode_set(mode="OBJECT")

    def pose(held, even):
        held.rotation_mode = chance.choice(["XYZ", "YZX", "ZXY", "XZY", "YXZ", "ZYX"])
        held.location = [chance.uniform(-2, 2) for _ in range(3)]
        held.rotation_euler = [chance.uniform(-3, 3) for _ in range(3)]
        held.scale = [chance.uniform(0.6, 1.5)] * 3 if even else [chance.uniform(0.5, 1.8) for _ in range(3)]

    def set_any(con):
        """Every setting of *con* by chance, each within what it can mean."""
        for prop in con.bl_rna.properties:
            name = prop.identifier
            if name in LEFT or prop.is_readonly or prop.type in ("POINTER", "COLLECTION", "STRING"):
                continue
            if prop.type == "BOOLEAN":
                setattr(con, name, [chance.random() < 0.6 for _ in range(prop.array_length)] if prop.array_length else chance.random() < 0.6)
            elif prop.type == "ENUM":
                try:
                    setattr(con, name, chance.choice([item.identifier for item in prop.enum_items]))
                except TypeError:  # one this type of constraint does not take
                    continue
            elif prop.type == "FLOAT" and not prop.is_array:
                value = chance.uniform(0.2, 1.6) if "max" in name else chance.uniform(-1.2, 0.6)
                if name in ("rest_length", "distance", "volume", "power", "bulge"):
                    value = chance.uniform(0.3, 2.5)
                elif name == "bulge_max":
                    value = chance.uniform(1, 2)
                elif name in ("bulge_min", "bulge_smooth", "head_tail"):
                    value = chance.random()
                elif name.startswith("to_") and name.endswith("_scale"):
                    value = abs(value) + 0.1  # a size mapped through none is a half turn, whose half Blender takes either way
                setattr(con, name, value)
        for word in ("use_deform_preserve_volume", "use_bone_envelopes"):
            if hasattr(con, word):
                setattr(con, word, False)
        for word in ("owner_space", "target_space"):
            if hasattr(con, word):
                for one in chance.sample(["WORLD", "LOCAL", "CUSTOM", "POSE", "LOCAL_WITH_PARENT", "LOCAL_OWNER_ORIENT"], 6):
                    try:
                        setattr(con, word, one)
                        break
                    except TypeError:  # one its owner has none of
                        continue
        con.space_object = space

    def aim(con, bone):
        if con.type == "ARMATURE":
            for name in ("b0", "b3") if bone in ("", "b2") else ("b1", "b2") if bone == "b3" else ("b3",):
                held = con.targets.new()
                held.target, held.subtarget, held.weight = rig, name, chance.random()
        elif hasattr(con, "target"):
            con.target = chance.choice([ridden, lead, rig])
            if con.target == rig:
                con.subtarget = "b3" if bone != "b3" else "b1"
        if con.type == "CHILD_OF":
            size = Vector((0.8, 1.3, 0.9)) if chance.random() < 0.7 else None
            con.inverse_matrix = Matrix.LocRotScale(Vector((0.4, 0.1, -0.6)), Euler((0.5, -0.2, 0.9)), size)
            con.set_inverse_pending = False

    def inherits(whole):
        """What each bone under another takes of it, by chance; with *whole*, all of it."""
        for name in ("b0", "b1", "b2"):
            bone = data.bones[name]
            bone.use_local_location = whole or taking.random() < 0.6
            bone.use_inherit_rotation = whole or taking.random() < 0.7
            bone.inherit_scale = "FULL" if whole else taking.choice(["FULL", "FIX_SHEAR", "ALIGNED", "AVERAGE", "NONE", "NONE_LEGACY"])

    def world(name):
        obj, _, bone = name.partition("|")
        held = bpy.data.objects[obj]
        return held.matrix_world @ held.pose.bones[bone].matrix if bone else held.matrix_world.copy()

    def numbers(stands):
        """*stands* as the numbers a program reads of a place (``StackProgram.PLACE``)."""
        return dict(zip(StackProgram.PLACE, (v for col in range(4) for v in stands.col[col].to_3d())))

    for kind in KINDS:
        off, refused, errors = [], {}, []
        for trial in range(TRIALS):
            inherits(whole=trial % 2 == 0)
            for held in (over, above, space, rig, *rig.pose.bones):
                pose(held, True)
            if trial % 2:  # a parent of uneven size, which its child takes in part
                rig.pose.bones["b0"].scale = [taking.uniform(0.6, 1.6) for _ in range(3)]
            for held in (under, free, ridden, lead):
                pose(held, chance.random() < 0.2)
            owner = chance.choice([under, free, *(rig.pose.bones[name] for name in ("b0", "b2", "b3"))])
            obj = owner.id_data
            bone = "" if owner == obj else owner.name
            cons = [owner.constraints.new(kind) for _ in range(1 if trial % 4 else 2)]
            for con in cons:
                set_any(con)
                aim(con, bone)
                con.influence = chance.choice([1.0, 1.0, chance.random()])
                con.mute = True
            layer.update()
            own = world(f"{obj.name}|{bone}")
            if bone and RigUtils.takes_part(owner):  # stated under the whole of its parent: what it takes of that is the program's
                own = obj.matrix_world @ RigUtils.posed_whole(owner, owner.matrix_basis)
            for con in cons:
                con.mute = False
            layer.update()
            want = world(f"{obj.name}|{bone}")
            try:
                made = StackProgram.of(owner, cons, [con.influence for con in cons], lambda held, name: f"{held.name}|{name}")
                given = {}
                for at, source in enumerate(made.sources):
                    mine = source.get("own") and source["id"] == f"{obj.name}|{bone}"
                    given[at] = source["weight"] if "weight" in source else numbers(own if mine else world(source["id"]))[source["part"]]
                out = ptk.RigProgram.run(made.text(), given)
                far = max(abs(out[3 * col + row] - want[row][col]) for row in range(3) for col in range(4))
                if far > NEAR:
                    off.append((round(far, 4), trial, f"{obj.name}|{bone}", made.stated))
            except ptk.RigRefusal as error:
                refused[str(error)] = refused.get(str(error), 0) + 1
            except Exception:  # noqa: BLE001 - a trial that raised is a failed one
                errors.append(traceback.format_exc()[-400:])
            for con in cons:
                owner.constraints.remove(con)
        check(f"{kind}: what a file says plays as Blender does", not off and not errors, (len(off), max(off, key=lambda one: one[0], default=None), errors[:1]))
        check(f"{kind}: a bone that takes part of what its parent does is one it says", not any("part of" in why for why in refused), refused)
        said = TRIALS - sum(refused.values())
        check(f"{kind}: and most of what it can be set to is said", said >= TRIALS * 0.4, (said, refused))
except Exception:  # noqa: BLE001 - reported as a failed suite
    lines.append("FAIL the run -- " + traceback.format_exc())

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
