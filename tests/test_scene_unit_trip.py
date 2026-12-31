# coding=utf-8
"""A rig made in a scene of any Unit Scale, there and back twice: a Blender unit is a centimeter
in one, an inch in another, and a meter where the scene has no unit system. Each stands in Maya and
comes home where it stood, into a scene of its own unit and into one that counts otherwise, run by
what ran it, and shown in the units it was worked in.

Run: blender -b --factory-startup --python blendertk/tests/test_scene_unit_trip.py
"""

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


tmp = tempfile.mkdtemp(prefix="btk_scene_unit_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 6, 12, 17.5, 24)
    #: ``{a scene: (its unit system, its Unit Scale, the meters in one unit of it, its display units, its angles')}``.
    SCENES = {
        "centimeters": ("METRIC", 0.01, 0.01, "CENTIMETERS", "DEGREES"),
        "inches": ("IMPERIAL", 0.0254, 0.0254, "INCHES", "RADIANS"),
        "none": ("NONE", 0.01, 1.0, "ADAPTIVE", "DEGREES"),
        "meters": ("METRIC", 1.0, 1.0, "METERS", "DEGREES"),
    }
    baked, inner = [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        baked.extend((said or {}).get("baked") or [])
        return said

    ptk.RigTransfer.apply = classmethod(told)

    def opened(system, scale, _meters, shown="", angle="DEGREES"):
        """An empty scene of that unit, shown in what its unit system starts with where none is said."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        units = scene.unit_settings
        units.system, units.system_rotation, units.scale_length = system, angle, scale
        if shown:
            units.length_unit = shown
        scene.frame_start, scene.frame_end = 1, 24
        return scene

    def make(scene, unit):
        """The rig, every length of it given in meters and held in units of *unit* meters."""

        def link(name, data=None, at=(0.0, 0.0, 0.0)):
            obj = bpy.data.objects.new(name, data)
            scene.collection.objects.link(obj)
            obj.location = [v / unit for v in at]
            return obj

        def keyed(obj, path, *rows):
            by = unit if path == "location" else 1.0
            for frame, value in zip((1, 12, 24), rows):
                setattr(obj, path, [v / by for v in value])
                obj.keyframe_insert(path, frame=frame)

        lead = link("lead")
        keyed(lead, "location", (0.2, 0.1, 0.0), (0.8, -0.5, 0.4), (-0.3, 0.6, 1.0))
        keyed(lead, "rotation_euler", (0.0, 0.0, 0.0), (0.4, 0.2, 0.9), (0.1, -0.5, 0.3))
        for name, kind, said in (
            ("near", "COPY_LOCATION", {"use_offset": True}),
            ("child", "CHILD_OF", {}),
            ("kept", "LIMIT_DISTANCE", {"distance": 0.5 / unit, "limit_mode": "LIMITDIST_ONSURFACE"}),
        ):
            con = link(name, at=(0.3, -0.2, 0.5)).constraints.new(kind)
            con.target = lead
            for word, value in said.items():
                setattr(con, word, value)

        def driven(obj, path, index, expression, *told):
            driver = obj.driver_add(path, index).driver
            driver.type, driver.expression = "SCRIPTED", expression
            for at, (kind, ends) in enumerate(told):
                read = driver.variables.new()
                read.name, read.type = "ab"[at], kind
                for target, (held, said) in zip(read.targets, ends):
                    target.id = held
                    if said:
                        target.data_path = said

        driven(link("told", at=(0.0, 1.0, 0.0)), "location", 0, f"a * 2 + {0.15 / unit!r}", ("SINGLE_PROP", [(lead, "location.x")]))
        driven(link("apart"), "location", 2, "a / 2", ("LOC_DIFF", [(lead, ""), (bpy.data.objects["told"], "")]))
        track = bpy.data.curves.new("track", "CURVE")
        track.dimensions = "3D"
        spline = track.splines.new("POLY")
        spline.points.add(3)
        for point, at in zip(spline.points, ((0, 0, 0), (0.5, 0, 0), (0.5, 0.7, 0.2), (1, 1, 0))):
            point.co = (*(v / unit for v in at), 1.0)
        track.use_path = True
        ride = link("ride").constraints.new("FOLLOW_PATH")
        ride.target, ride.use_fixed_location = link("track", track), True
        for frame, at in ((1, 0.0), (24, 1.0)):
            ride.offset_factor = at
            ride.keyframe_insert("offset_factor", frame=frame)

        rig = link("rig", bpy.data.armatures.new("rig"))
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for name, head, tail in (("up", (0, 0, 1), (0.05, 0, 0.6)), ("low", (0.05, 0, 0.6), (0, 0, 0.1)), ("end", (0, 0, 0.1), (0.2, 0, 0.1))):
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail, bone.parent = [v / unit for v in head], [v / unit for v in tail], above
            above = bone
        bpy.ops.object.mode_set(mode="OBJECT")
        goal, pole = link("goal"), link("pole", at=(1.0, 0.0, 0.6))
        keyed(goal, "location", (0.0, 0.0, 0.1), (0.3, 0.2, 0.4), (-0.2, 0.3, 0.3))
        solve = rig.pose.bones["low"].constraints.new("IK")
        solve.target, solve.pole_target, solve.chain_count = goal, pole, 2

    def stood(unit):
        """``{frame: {node: where it stands, in meters}}``."""
        out, scene = {}, bpy.context.scene
        for frame in FRAMES:
            scene.frame_set(int(frame), subframe=frame % 1.0)
            graph = bpy.context.evaluated_depsgraph_get()
            row = out[frame] = {}
            for obj in bpy.data.objects:
                held = obj.evaluated_get(graph)
                for bone in held.pose.bones if held.pose else ():
                    row[bone.name] = np.array((held.matrix_world @ bone.matrix).translation) * unit
                if obj.name in NAMES:
                    row[obj.name] = np.array(held.matrix_world.translation) * unit
        return out

    def off(truth, now, near):
        """What stands off by *near* meters or more."""
        worst = {}
        for frame, row in truth.items():
            for name, at in row.items():
                by = float(np.linalg.norm(at - now[frame][name])) if name in now[frame] else "gone"
                if by == "gone" or by > max(near, worst.get(name, 0.0)):
                    worst[name] = by
        return worst

    def in_file(path):
        text = ptk.MaText.load(path)
        values, crossing = ptk.MaEval(text), ptk.SceneCrossing("y", "cm", "z", "m")
        out = {}
        for frame in FRAMES:
            values.go(frame)
            out[frame] = {name: np.array(crossing.point(values.world(text.find(name)[0])[12:15])) for name in (*NAMES, "up", "low", "end")}
        return out, text

    NAMES = ("lead", "near", "child", "kept", "told", "apart", "ride", "goal", "pole")
    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else SCENES
    for case, (system, scale, unit, shown, angle) in ((case, SCENES[case]) for case in asked):
        # Bug, fixed 2026-12-24: the rig was told as if a Blender unit were a meter whatever the scene
        # says one is, so in a scene of centimeters every record stood 100 times off and was baked.
        make(opened(system, scale, unit, shown, angle), unit)
        truth = stood(unit)
        for lap in (1, 2):
            at, path = f"{case}, lap {lap}", os.path.join(tmp, f"{case}{lap}.ma")
            del baked[:]
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
            check(f"{at}: nothing was baked for Maya", not baked, baked)
            now, text = in_file(path)
            check(f"{at}: each stands in Maya where it stood", not off(truth, now, 1e-4), off(truth, now, 1e-4))
            check(f"{at}: the file says the units it was worked in", ptk.MaTextScene.worked(text) == {"centimeters": ("cm", "deg"), "inches": ("in", "rad"), "none": ("cm", "deg"), "meters": ("cm", "deg")}[case], ptk.MaTextScene.worked(text))
            for into in ("meters", case) if case != "meters" else ("centimeters", "meters"):  # last, its own: the next lap leaves from it
                told_in = SCENES[into]
                scene = opened(*told_in[:3])
                del baked[:]
                MayaSceneImport().import_scene(path)
                check(f"{at}: nothing was baked in a scene of {into}", not baked, baked)
                home = stood(told_in[2])
                check(f"{at}: each stands in a scene of {into} where it stood", not off(truth, home, 1e-4), off(truth, home, 1e-4))
                units = scene.unit_settings
                check(f"{at}: shown in a scene of {into} in the units it was worked in", (units.length_unit, units.system_rotation) == (shown, angle), (units.length_unit, units.system_rotation))
                check(f"{at}: and what one unit of it is stays its own", abs(units.scale_length - told_in[1]) < 1e-6, units.scale_length)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
