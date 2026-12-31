# coding=utf-8
"""What drives a property that holds only whole numbers, or on and off (``WholeNumbers``), and how
a driver's own curve and paths are read (``RigUtils._driver_curve``, ``_target_path``): Maya
rounds such a number and Blender cuts it, so each app's driver is said as the other takes it, and
comes home in the words it left in.

Run: blender -b --factory-startup --python blendertk/tests/test_whole_numbers.py
"""

import os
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
    import math

    import bpy
    import numpy as np

    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils._whole_numbers import WholeNumbers

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    def empty(name):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        return obj

    # -------------------------------------------------------------- what a property holds
    held = empty("held")
    held["n"], held["on"], held["any"] = 3, True, 0.5
    kinds = {path: WholeNumbers.kind(held, path) for path in ('["n"]', '["on"]', '["any"]', "hide_viewport", "hide_render", "show_name", "empty_display_type", "gone")}
    want = {'["n"]': "whole", '["on"]': "truth", '["any"]': "", "hide_viewport": "hides", "hide_render": "hides", "show_name": "truth", "empty_display_type": "whole", "gone": ""}
    check("each property says what it holds", kinds == want, {path: (kinds[path], want[path]) for path in want if kinds[path] != want[path]})
    bent = bpy.data.objects.new("bent", bpy.data.meshes.new("bent"))
    scene.collection.objects.link(bent)
    bent.modifiers.new("m", "SIMPLE_DEFORM")
    for name in ("Basis", "k"):
        bent.shape_key_add(name=name)
    shapes = bent.data.shape_keys
    kinds = [WholeNumbers.kind(bent, f'modifiers["m"].{flag}') for flag in ("show_viewport", "show_render", "show_expanded")] + [WholeNumbers.kind(shapes, 'key_blocks["k"].mute')]
    check("what shows a modifier and what mutes a shape key are a node state's", kinds == ["works", "works", "truth", "idle"], kinds)
    check("a number of a vector is any number", WholeNumbers.kind(held, "location", 1) == "" and WholeNumbers.kind(held, "lock_location", 1) == "truth")

    # ---------------------------------------------------------- the words, there and home
    MAYA = {  # the graph's words, as Maya plays them: a whole number rounded, a switch on from a half
        "whole": lambda v: math.copysign(math.floor(abs(v) + 0.5), v),
        "truth": lambda v: float(abs(v) >= 0.5),
        "hides": lambda v: float(abs(v) < 0.5),  # the graph says what shows it
        "works": lambda v: float(not 0.5 <= v < 2.5),
        "idle": lambda v: float(0.5 <= v < 2.5),
    }
    PATHS = {"whole": '["n"]', "truth": '["on"]', "hides": "hide_viewport", "works": 'modifiers["m"].show_viewport', "idle": 'key_blocks["k"].mute'}
    VALUES = (-1.6, -1.5, -0.6, -0.5, -0.4, 0.0, 0.4, 0.5, 0.6, 0.99, 1.0, 1.5, 1.6, 2.5)
    source = empty("source")
    source["v"] = 0.0

    def played(kind, expression, points=None):
        """What Blender puts on a property of *kind* for each of ``VALUES``."""
        obj = {"works": bent, "idle": shapes}.get(kind) or empty("played")
        obj["n"], obj["on"] = 0, False
        obj.driver_remove(PATHS[kind])
        curve = RigUtils._driver_add(obj, PATHS[kind])
        curve.driver.type, curve.driver.expression = "SCRIPTED", expression
        variable = curve.driver.variables.new()
        variable.name = "a"
        variable.targets[0].id, variable.targets[0].data_path = source, '["v"]'
        if points is not None:
            curve.keyframe_points.clear()
            for x, y in points:
                curve.keyframe_points.insert(x, y).interpolation = "LINEAR"
            curve.extrapolation = "LINEAR"
        found = []
        for value in VALUES:
            source["v"] = value
            source.update_tag()
            scene.frame_set(scene.frame_current)
            found.append(float(obj.path_resolve(PATHS[kind])))
        if obj not in (bent, shapes):
            bpy.data.objects.remove(obj)
        return found

    for kind, maya in MAYA.items():
        for expr in ("a", "a * 2.0", "a > 0.45", "floor(a)", "1.0 - (a > 0.45)"):
            number = {"a": lambda v: v, "a * 2.0": lambda v: v * 2, "a > 0.45": lambda v: float(v > 0.45), "floor(a)": math.floor, "1.0 - (a > 0.45)": lambda v: 1.0 - (v > 0.45)}[expr]
            said = WholeNumbers.driven(kind, expr)
            got, wanted = played(kind, said), [maya(number(v)) for v in VALUES]
            check(f"{kind}, {expr}: Blender shows what Maya does", got == wanted, (said, list(zip(VALUES, got, wanted))))
            back = WholeNumbers.stated(kind, said)
            again = WholeNumbers.driven(kind, back)
            check(f"{kind}, {expr}: home, and out again in the same words", again == said, (said, back, again))
        # A driver made in Blender: what its cut computes is what Maya's rounding must give.
        for expr in ("a", "a * 2.0"):
            stated = WholeNumbers.stated(kind, expr)
            check(f"{kind}, {expr} made in Blender: comes back as it was written", WholeNumbers.driven(kind, stated).replace(" ", "").strip("()") == expr.replace(" ", ""), (stated, WholeNumbers.driven(kind, stated)))

    # ---------------------------------------------------------- the keys, there and home
    # Bug, fixed 2026-12-29: a driven key that takes a node state from 3 to 1 was refused as one that switches
    # its deformer on, off and on again.
    for kind, maya in MAYA.items():
        for low, high in ((0.0, 3.0),) if kind not in ("works", "idle") else ((0.0, 1.0), (3.0, 1.0), (1.0, 3.0), (2.0, 0.0), (1.0, 2.0), (3.0, 5.0)):
            points, reach = [(0.0, low), (3.0, high)], tuple(sorted((low, high)))
            keys, way = WholeNumbers.driven_keys(kind, [low, high], reach)
            got = played(kind, "a", [(x, y) for (x, _), y in zip(points, keys)])
            rows = [(v, g, maya(low + (high - low) * v / 3.0)) for v, g in zip(VALUES, got) if 0.0 <= v <= 3.0]
            check(f"{kind}, keys from {low} to {high}: Blender shows what Maya does", all(g == m for _v, g, m in rows), (keys, rows))
            check(f"{kind}, keys from {low} to {high}: their slopes go as they do", way == (1.0 if (keys[1] - keys[0]) * (high - low) > 0 else -1.0), (keys, way))
            back = WholeNumbers.stated_keys(kind, keys, tuple(sorted(keys)))
            check(f"{kind}, keys from {low} to {high}: home as they were", back == ([low, high], way) or np.abs(np.subtract(back[0], [low, high])).max() < 1e-9 and back[1] == way, (keys, back))
    whole = [0.0, 1.0, 4.0]
    check("keys made in Blender come back as they were", WholeNumbers.driven_keys("whole", WholeNumbers.stated_keys("whole", whole, (0.0, 4.0))[0], (0.0, 4.0))[0] == whole)
    for kind in ("works", "idle"):
        check(f"{kind}, keys: no one cut says a state that goes past both ends", WholeNumbers.driven_keys(kind, [0.0, 5.0], (0.0, 5.0)) is None)
        check(f"{kind}, keys made in Blender: nor one that runs on past the state it says", WholeNumbers.stated_keys(kind, [1.0, 0.0], (-9.0, 9.0)) is None)
        for made in ([0.0, 1.0], [1.0, 0.0], [0.5, 1.5]):
            back = WholeNumbers.stated_keys(kind, made, tuple(sorted(made)))[0]
            again = WholeNumbers.driven_keys(kind, back, tuple(sorted(back)))[0]
            check(f"{kind}, keys made in Blender: {made} come back as they were", np.abs(np.subtract(again, made)).max() < 2e-4, (made, back, again))

    # ---------------------------------------------------------- a driver's own curve, and paths
    # Bug, fixed 2026-12-23: a driven key from 0 to 1 that holds past its ends was read as the two
    # keys Blender starts a driver with, and lost its ends.
    seed = held.driver_add("location", 0)
    check("the keys a new driver starts with are no map", RigUtils._driver_curve(seed) == ("{0}", [], ("", "")), RigUtils._driver_curve(seed))
    if not len(seed.keyframe_points):
        for at in (0.0, 1.0):
            seed.keyframe_points.insert(at, at).interpolation = "LINEAR"
    seed.extrapolation = "CONSTANT"
    check("the same two keys that hold past their ends are one", RigUtils._driver_curve(seed)[1] == [(0.0, 0.0), (1.0, 1.0)], RigUtils._driver_curve(seed))
    seed.extrapolation = "LINEAR"
    seed.keyframe_points.insert(0.5, 0.8)
    check("and so is a bend between them", len(RigUtils._driver_curve(seed)[1]) == 3)
    # Bug, fixed 2026-12-23: a driver that called a number by its letter was opaque.
    target = seed.driver.variables.new().targets[0]
    target.id = held
    bone = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    scene.collection.objects.link(bone)
    for path, wanted in (("location.y", "location[1]"), ("rotation_quaternion.w", "rotation_quaternion[0]"), ("rotation_quaternion.x", "rotation_quaternion[1]"), ("color.a", "color[3]"), ("location[2]", "location[2]"), ('["n"]', '["n"]'), ("gone.x", "gone.x")):
        target.data_path = path
        check(f"{path} is {wanted}", RigUtils._target_path(target) == wanted, RigUtils._target_path(target))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
