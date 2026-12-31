# coding=utf-8
"""A scene made in Blender whose drivers read what a rigger reads: another object's or bone's
place, turn, size, twist or quaternion, in any space and any order, a number of its matrix, and the
frame itself. There
and back twice, each is a driver of the same number still, and nothing is baked.

(The same from Maya's side: ``test_maya_scene_trip``.)

Run: blender -b --factory-startup --python blendertk/tests/test_driver_trip.py
"""

import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_driver_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    HOW = {"RIG_MODE": "rig"}
    baked, inner = [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        baked.extend((said or {}).get("baked") or [])
        return said

    ptk.RigTransfer.apply = classmethod(told)

    def far(off, name, by):
        off[name] = ptk.RigVerify.worst((off.get(name, 0.0), float(by)))

    def worst(off, near):
        return {name: round(by, 4) for name, by in off.items() if not by < near}

    # Bugs, fixed 2026-12-22: a driver of another node's turn or size in the world, of a twist or
    # of a quaternion came home baked, or as a driver of another number.
    FRAMES = (1, 5, 9, 12, 14, 18, 21, 24)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24

    def empty(name, parent=None, location=(0.0, 0.0, 0.0)):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.parent, obj.location = parent, location
        return obj

    def keyed(owner, path, index, *rows):
        for frame, value in rows:
            getattr(owner, path)[index] = value
            owner.keyframe_insert(path, index=index, frame=frame)

    top = empty("top")
    keyed(top, "rotation_euler", 2, (1, 0.0), (24, 1.2))
    kid = empty("kid", top, (2.0, 0.0, 1.0))
    kid.rotation_mode = "ZXY"
    for index, (first, middle, last) in enumerate(((0.0, 2.6, -2.8), (0.0, 1.9, 0.4), (0.0, -0.8, 3.0))):
        keyed(kid, "rotation_euler", index, (1, first), (12, middle), (24, last))
    keyed(kid, "scale", 0, (1, 1.0), (24, 2.0))
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    scene.collection.objects.link(rig)
    rig.location = (5.0, 0.0, 0.0)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    arm, fore = (rig.data.edit_bones.new(name) for name in ("arm", "fore"))
    arm.head, arm.tail, fore.head, fore.tail = (0, 0, 0), (0, 0, 1), (0, 0, 1), (1, 0, 1.2)
    fore.parent, fore.roll = arm, 0.4
    for at, name in enumerate(("led", "grown"), 1):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent, bone.roll = (at, 0.3, 0.0), (at + 0.2, 0.5, 0.9), arm, 0.3 * at
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, turned in (("arm", ((0.0, 0.5, 0.25), (0.0, 0.9, 0.45), (0.0, -0.4, -0.2))), ("fore", ((0.0, 1.1, -0.6), (0.0, 2.4, -2.0), (0.0, 0.7, 0.2)))):
        rig.pose.bones[name].rotation_mode = "XYZ"
        for index, row in enumerate(turned):
            keyed(rig.pose.bones[name], "rotation_euler", index, *zip((1, 12, 24), row))

    #: name: what it reads (the object, its bone, the number, the space, the mode), what it drives, how.
    READS = {
        **{f"w_auto_{axis}": (kid, "", f"ROT_{axis}", "WORLD_SPACE", "AUTO", ("location", 2), "v") for axis in "XYZ"},
        **{f"b_auto_{axis}": (rig, "fore", f"ROT_{axis}", "WORLD_SPACE", "AUTO", ("location", 2), "v * 0.5") for axis in "XYZ"},
        "w_yxz": (kid, "", "ROT_Y", "WORLD_SPACE", "YXZ", ("rotation_euler", 1), "v"),
        "b_twist_w": (rig, "fore", "ROT_Y", "WORLD_SPACE", "SWING_TWIST_Y", ("rotation_euler", 1), "v"),
        "b_twist_l": (rig, "fore", "ROT_Y", "LOCAL_SPACE", "SWING_TWIST_Y", ("rotation_euler", 1), "v"),
        "k_twist_l": (kid, "", "ROT_X", "LOCAL_SPACE", "SWING_TWIST_X", ("location", 2), "v"),
        "b_quat": (rig, "fore", "ROT_X", "WORLD_SPACE", "QUATERNION", ("location", 2), "v"),
        "b_quat_w": (rig, "fore", "ROT_W", "WORLD_SPACE", "QUATERNION", ("location", 2), "v"),
        "b_order": (rig, "fore", "ROT_Z", "LOCAL_SPACE", "ZYX", ("location", 2), "v"),
        "w_scale": (kid, "", "SCALE_X", "WORLD_SPACE", "AUTO", ("location", 2), "v"),
        "top_twist": (top, "", "ROT_Z", "WORLD_SPACE", "SWING_TWIST_Z", ("location", 2), "v"),
        "w_loc": (kid, "", "LOC_X", "WORLD_SPACE", "AUTO", ("location", 2), "sin(v)"),
    }
    for at, (name, (target, bone, number, space, mode, (path, index), expression)) in enumerate(READS.items()):
        driver = empty(name, None, (float(at), -3.0, 0.0)).driver_add(path, index).driver
        driver.type, driver.expression = "SCRIPTED", expression
        variable = driver.variables.new()
        variable.name, variable.type = "v", "TRANSFORMS"
        slot = variable.targets[0]
        slot.id, slot.bone_target, slot.transform_type, slot.transform_space, slot.rotation_mode = target, bone, number, space, mode

    # Bug, fixed 2026-12-23: a driver that reads the frame came home as keys.
    TIMED = {
        "t_slide": (("location", 0), "frame * 0.1"),
        "t_spin": (("rotation_euler", 2), "frame / 24 * 6.2831853"),
        "t_wave": (("location", 2), "sin(frame / 5)"),
        "t_size": (("scale", 0), "1 + frame / 24"),
        "t_beat": (("location", 1), "1.0 if fmod(frame, 10) < 5 else 0.0"),
    }
    for name, ((path, index), expression) in TIMED.items():
        driver = empty(name).driver_add(path, index).driver
        driver.type, driver.expression = "SCRIPTED", expression

    # Bug, fixed 2026-12-23: a driver that reads a number of a matrix, as a rigger tells which way
    # an axis looks, came home as keys.
    NUMBERS = {
        "m_axis": (kid, "matrix_world[0][2]"),
        "m_bone": (rig, 'pose.bones["fore"].matrix[1][2]'),
        "m_bone_at": (rig, 'pose.bones["fore"].matrix[3][0]'),
        "m_scaled": (kid, "matrix_world[1][0]"),
    }
    for name, (source, path) in NUMBERS.items():
        driver = empty(name).driver_add("location", 1).driver
        driver.type, driver.expression = "SCRIPTED", "v * 2"
        variable = driver.variables.new()
        variable.name, variable.type = "v", "SINGLE_PROP"
        variable.targets[0].id, variable.targets[0].data_path = source, path
    # Bug, fixed 2026-12-23: a driver of the angle between two nodes, or of their distance told in
    # the spaces they stand in themselves, came home as keys.
    empty("still_one", None, (1.0, 2.0, 0.0))
    PAIRS = {
        "p_angle": ("ROTATION_DIFF", (kid, ""), (top, ""), "WORLD_SPACE", "v * 0.5"),
        "p_bones": ("ROTATION_DIFF", (rig, "fore"), (kid, ""), "WORLD_SPACE", "v"),
        "p_twice": ("ROTATION_DIFF", (rig, "fore"), (top, ""), "WORLD_SPACE", "v * v if v > 0.5 else v"),
        "p_apart": ("LOC_DIFF", (top, ""), (bpy.data.objects["still_one"], ""), "LOCAL_SPACE", "v"),
    }
    for name, (kind, *ends, space, expression) in PAIRS.items():
        driver = empty(name).driver_add("location", 1).driver
        driver.type, driver.expression = "SCRIPTED", expression
        variable = driver.variables.new()
        variable.name, variable.type = "v", kind
        for slot, (slot_id, bone) in zip(variable.targets, ends):
            slot.id, slot.bone_target, slot.transform_space = slot_id, bone, space
    # Bug, fixed 2026-12-23: a driver of a number alone came home as keys.
    empty("held").driver_add("rotation_euler", 1).driver.expression = "0.5"

    # Bug, fixed 2026-12-23: a bone came home with a key a frame beneath each driver of its channels.
    for name, path, index in (("led", "rotation_euler", 1), ("grown", "scale", 0)):
        rig.pose.bones[name].rotation_mode = "XYZ"
        driver = rig.pose.bones[name].driver_add(path, index).driver
        driver.expression, variable = "v * 0.5", driver.variables.new()
        variable.name, variable.targets[0].id, variable.targets[0].data_path = "v", kid, "scale[0]"

    # Bug, fixed 2026-12-23: what the modifiers of a driver's curve make of it was left out, unsaid: a
    # generator's formula came home as the number itself, a wheel's repeats as one turn.
    control = empty("control")
    keyed(control, "location", 0, (1, -3.3), (24, 5.4))
    ROW, BENT = ((0.0, 0.0), (2.0, 1.0)), ((0.0, 0.2), (0.9, 1.4), (2.0, 1.0))
    #: name: the curve's keys (None: a new driver's), its modifiers, what it drives.
    CURVED = {
        "c_poly": (None, [("GENERATOR", {"poly_order": 2, "coefficients": (1.0, 2.0, 0.5)})], ("location", 2)),
        "c_turn": ((), [("GENERATOR", {"coefficients": (0.1, 0.7)})], ("rotation_euler", 2)),
        "c_factors": (None, [("GENERATOR", {"mode": "POLYNOMIAL_FACTORISED", "poly_order": 2, "coefficients": (1.0, 2.0, 0.5, 3.0)})], ("location", 2)),
        "c_added": (None, [("GENERATOR", {"coefficients": (0.5, 0.25), "use_additive": True})], ("location", 2)),
        "c_over_keys": (ROW, [("GENERATOR", {"coefficients": (0.5, 0.25)})], ("location", 2)),
        "c_wave": (None, [("FNGENERATOR", {"amplitude": 0.8, "phase_multiplier": 1.5, "phase_offset": 0.3, "value_offset": 0.2})], ("location", 2)),
        "c_held": (None, [("LIMITS", {"use_min_y": True, "min_y": -0.5, "use_max_y": True, "max_y": 1.2})], ("location", 2)),
        "c_held_x": (None, [("LIMITS", {"use_min_x": True, "min_x": -0.5, "use_max_x": True, "max_x": 1.2})], ("location", 2)),
        "c_repeat": (ROW, [("CYCLES", {"mode_before": "REPEAT", "mode_after": "REPEAT"})], ("location", 2)),
        "c_on": (BENT, [("CYCLES", {"mode_before": "REPEAT_OFFSET", "mode_after": "REPEAT_OFFSET"})], ("rotation_euler", 1)),
        "c_mirror": (BENT, [("CYCLES", {"mode_before": "MIRROR", "mode_after": "MIRROR"})], ("location", 2)),
        "c_one_side": (BENT, [("CYCLES", {"mode_before": "NONE", "mode_after": "REPEAT_OFFSET"})], ("location", 2)),
        "c_muted": (BENT, [("GENERATOR", {"coefficients": (9.0, 9.0), "mute": True})], ("location", 2)),
    }

    def curved(name, points, modifiers, path, index):
        fc = empty(name).driver_add(path, index)
        variable = fc.driver.variables.new()
        variable.name, variable.type = "v", "SINGLE_PROP"
        variable.targets[0].id, variable.targets[0].data_path = control, "location[0]"
        fc.driver.expression = "v"
        if points is not None:
            fc.keyframe_points.clear()
            for point in points:
                fc.keyframe_points.insert(*point).interpolation = "LINEAR" if points is ROW else "BEZIER"
            fc.extrapolation = "CONSTANT"
        for kind, settings in modifiers:
            made = fc.modifiers.new(kind)
            for word, value in settings.items():
                setattr(made, word, value)

    for name, (points, modifiers, drives) in CURVED.items():
        curved(name, points, modifiers, *drives)
    CYCLED = [name for name, (_points, modifiers, _drives) in CURVED.items() if modifiers[0][0] == "CYCLES"]
    EVERY = (*READS, *TIMED, *NUMBERS, *PAIRS, "held", *CURVED)

    def repeats():
        """How each curve that repeats goes on, before its keys and after."""
        found = {name: [m for fc in bpy.data.objects[name].animation_data.drivers for m in fc.modifiers] for name in CYCLED if bpy.data.objects[name].animation_data}
        return {name: [(m.type, m.mode_before, m.mode_after) for m in held] for name, held in found.items()}

    def read():
        """What each driver's variables read, and whether the frame moves it."""
        found = {}
        for name in EVERY:
            obj = bpy.data.objects.get(name)
            curves = obj.animation_data.drivers if obj is not None and obj.animation_data else ()
            slots = [(v.type, v.targets[0], v.targets) for curve in curves for v in curve.driver.variables]
            found[name] = [(kind, s.transform_type, s.transform_space, s.rotation_mode if s.transform_type.startswith("ROT") else "") if kind == "TRANSFORMS" else (kind, *(s.id.name for s in every), s.data_path) for kind, s, every in slots]
            found[name] += ["frame" for curve in curves if "frame" in curve.driver.expression] or [len(curves)]
        return found

    def stands():
        found = {}
        for frame in FRAMES:
            CoreUtils.frame_player()(frame)
            found[frame] = {name: np.array(bpy.data.objects[name].matrix_world) for name in EVERY if name in bpy.data.objects}
        return found

    first, variables, gone_on = stands(), read(), repeats()
    del baked[:]
    for lap in (1, 2):
        out = os.path.join(tmp, f"made{lap}.ma")
        MayaBridge().write_transfer(out, params=HOW)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)
        now, off = stands(), {}
        for frame, nodes in first.items():
            for name, world in nodes.items():
                far(off, name, np.abs(now[frame][name] - world).max() if name in now[frame] else math.inf)
        check(f"lap {lap}: each stands where it did", not worst(off, 1e-3), worst(off, 1e-3))
        check(f"lap {lap}: nothing was baked", not baked, baked)
        again = read()
        beneath = []
        for obj in bpy.data.objects:
            driven = {(fc.data_path, fc.array_index) for fc in (obj.animation_data.drivers if obj.animation_data else ())}
            beneath += [(obj.name, fc.data_path, len(fc.keyframe_points)) for fc in AnimUtils.get_fcurves(obj) if (fc.data_path, fc.array_index) in driven]
        check(f"lap {lap}: no key is left beneath a driver", not beneath, beneath)
        check(f"lap {lap}: each driver reads what it did", again == variables, {name: (variables[name], again[name]) for name in EVERY if again[name] != variables[name]})
        check(f"lap {lap}: each curve that repeats goes on as it did", repeats() == gone_on, repeats())

    # A modifier no graph of another app holds is said, and what it moves keeps its motion.
    noisy = {
        "n_noise": [("NOISE", {"strength": 2.0, "scale": 0.7})],
        "n_part": [("GENERATOR", {"coefficients": (0.0, 3.0), "use_influence": True, "influence": 0.4})],
        "n_count": [("CYCLES", {"mode_after": "REPEAT", "cycles_after": 1})],
    }
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    control = empty("control")
    keyed(control, "location", 0, (1, -3.3), (24, 5.4))
    for name, modifiers in noisy.items():
        curved(name, ROW, modifiers, "location", 2)
    EVERY = tuple(noisy)
    first = stands()
    del baked[:]
    out = os.path.join(tmp, "noisy.ma")
    MayaBridge().write_transfer(out, params=HOW)
    check("each of what no record holds is said", all(any(name in str(row) for row in baked) for name in noisy), baked)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(out)
    now, off = stands(), {}
    for frame, nodes in first.items():
        for name, world in nodes.items():
            far(off, name, np.abs(now[frame][name] - world).max())
    check("and moves as it did", not worst(off, 1e-3), worst(off, 1e-3))

    # Bug, fixed 2026-12-29: an influence a driver reads, of a constraint keys mute and whose name begins
    # as no attribute's of Maya's can, was a fault: what read it, and what it held, came baked.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    lead, held, reader = (empty(name) for name in ("lead", "held", "reader"))
    keyed(lead, "location", 0, (1, 0.0), (24, 3.0))
    con = held.constraints.new("COPY_LOCATION")
    con.name, con.target, con.influence = "3rd", lead, 0.7
    for frame, off in ((1, False), (12, True)):
        con.mute = off
        con.keyframe_insert("mute", frame=frame)
    driver = reader.driver_add("location", 0).driver
    driver.expression, var = "v * 2", driver.variables.new()
    var.name, var.targets[0].id, var.targets[0].data_path = "v", held, 'constraints["3rd"].influence'
    EVERY = ("held", "reader")
    first, out = stands(), os.path.join(tmp, "third.ma")
    for lap in (1, 2):
        del baked[:]
        MayaBridge().write_transfer(out, params=HOW)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)
        now, off = stands(), {}
        for frame, nodes in first.items():
            for name, world in nodes.items():
                far(off, name, np.abs(now[frame][name] - world).max())
        check(f"lap {lap}: an influence of a constraint called by a number, read, is live and plays", not baked and not worst(off, 1e-3), (baked, worst(off, 1e-3)))

    # Bug, fixed 2026-12-24: Maya's step to the next key's value, driven, was refit and off by
    # nearly its whole size. Its keys stand half a centimeter apart here, as a control slides.
    XS, YS = (0.0, 0.5, 1.0, 3.0), (0.0, 2.0, -1.0, 4.0)
    text = ["//Maya ASCII 2025 scene", 'requires maya "2025";', "currentUnit -l centimeter -a degree -t film;", 'createNode transform -n "ctl";', 'createNode transform -n "steps";']
    text += ['createNode animCurveUL -n "steps_c";', '\tsetAttr ".tan" 9;', '\tsetAttr ".wgt" no;', '\tsetAttr -s 4 ".ktv[0:3]" ' + " ".join(f"{x} {y}" for x, y in zip(XS, YS)) + ";"]
    text += ['\tsetAttr -s 4 ".kot[0:3]" 17 17 17 9;', 'connectAttr "ctl.tx" "steps_c.i";', 'connectAttr "steps_c.o" "steps.tx";']
    out = os.path.join(tmp, "steps0.ma")
    with open(out, "w", encoding="utf-8") as file:
        file.write("\n".join(text) + "\n")
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)
        off = {}
        for x in np.arange(-0.4375, 3.5, 0.125):
            bpy.data.objects["ctl"].location[0] = x / 100.0
            bpy.context.view_layer.update()
            plays = bpy.data.objects["steps"].evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation.x * 100.0
            far(off, float(x), abs(plays - YS[min(sum(x > at for at in XS), 3)]))
        check(f"lap {lap}: a driven step to the next key's value plays", not worst(off, 1e-3), worst(off, 1e-3))
        out = os.path.join(tmp, f"steps{lap}.ma")
        MayaBridge().write_transfer(out, params=HOW)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
