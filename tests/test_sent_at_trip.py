# coding=utf-8
"""A scene says one thing of itself whatever frame it stands at as it is sent: sent from its first
frame, one in the middle, half a frame and its last, its file is the same to the byte but for the
frame it opens at, and comes home as the scene it was, twice. Bones an IK stretches, bones that take
a part of their parent's size, a hose that fits its curve over a chain bent at rest, constraints, a
skin and numbers read off bones; and each once more where the first frame, which all of it is
measured at (``ptk.MaEval.measured_at``), is as uneven, stretched and turned as any. And a rig under
a group that pops in out of next to nothing, measured where it has come to its size.

Run: blender -b --factory-startup --python blendertk/tests/test_sent_at_trip.py [-- <scene>_<first> ...]
"""

import math
import os
import re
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
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {str(detail)[:900]}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_sent_at_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    #: The frames each scene is sent from, and those it is looked at in.
    SENT, LOOKED = (1.0, 12.0, 13.5, 24.0), (1, 7, 12, 18, 24)

    def link(name, data=None, parent=None, **settings):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent
        for setting, value in settings.items():
            setattr(obj, setting, value)
        return obj

    def keyed(owner, path, values):
        """*owner*'s *path* keyed at each frame of *values*."""
        for frame, value in values.items():
            setattr(owner, path, value)
            owner.keyframe_insert(path, frame=frame)

    def held_by(owner, kind, **settings):
        con = owner.constraints.new(kind)
        for name, value in settings.items():
            setattr(con, name, value)
        return con

    def armed(name, **bones):
        """An armature with *bones*, ``{name: (head, tail, its parent or None)}``, turned by angles: its pose bones."""
        arm = link(name, bpy.data.armatures.new(name))
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        for bone, (head, tail, parent) in bones.items():
            made = arm.data.edit_bones.new(bone)
            made.head, made.tail, made.parent = head, tail, arm.data.edit_bones.get(parent or "")
        bpy.ops.object.mode_set(mode="OBJECT")
        for bone in arm.pose.bones:
            bone.rotation_mode = "XYZ"
        return arm.pose.bones

    def sheet(name, size=1.0, count=4, **settings):
        """A square of *count* by *count* points."""
        points = [(size * (x / (count - 1) - 0.5), size * (y / (count - 1) - 0.5), 0.0) for y in range(count) for x in range(count)]
        faces = [(at, at + 1, at + count + 1, at + count) for y in range(count - 1) for at in range(y * count, y * count + count - 1)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points, [], faces)
        return link(name, mesh, **settings)

    #: The scenes no solver of Maya's bends as theirs does, so whose chains play as keys there: Blender's own again at home.
    KEYED = {"stretching": ["/Long/up", "/Long/up/lo", "/Long/up/lo/toe"]}

    # ---- the scenes: each told where its motion stands at the first frame, at rest or in the midst of it
    def taking(first):
        """Bug, fixed 2026-12-30: a bone that takes its parent's size *Aligned* came home taking none, keyed."""
        for how in ("ALIGNED", "AVERAGE", "NONE"):
            pose = armed(how, a=((0, 0, 0), (0, 0, 1), None), b=((0, 0, 1), (0, 0.5, 1.8), "a"), c=((0, 0.5, 1.8), (0, 0.6, 2.6), "b"), side=((0.3, 0, 0.5), (0.9, 0, 0.7), "a"))
            keyed(pose["a"], "scale", {1: (1.4, 0.7, 1.2) if first else (1, 1, 1), 12: (1.5, 0.8, 1.2), 24: (1, 2, 1)})
            keyed(pose["a"], "rotation_euler", {1: (0.2, 0.5, 0.1) if first else (0, 0, 0), 12: (0.5, 0.3, 0), 24: (0, 0, 0.6)})
            keyed(pose["b"], "rotation_euler", {1: (0.4, 0, 0.3) if first else (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 0.5, 0.2)})
            for name in ("b", "c", "side"):
                pose[name].bone.inherit_scale = how

    def stretching(first):
        """Bug, fixed 2026-12-30: a bone an IK stretches came home as long as it was stretched where its scene stood."""
        goal = link("goal")
        keyed(goal, "location", {1: (0.4, 0.3, -1.2) if first else (0, 0, 0.6), 12: (0.5, 0, 0.2), 24: (0, 0.6, -1.5)})
        pose = armed("Long", up=((0, 0, 2), (0, -0.2, 1), None), lo=((0, -0.2, 1), (0, 0, 0), "up"), toe=((0, 0, 0), (0, -0.3, 0), "lo"))
        for name in ("up", "lo"):
            pose[name].ik_stretch = 0.3
        held_by(pose["lo"], "IK", target=goal, chain_count=2, use_stretch=True)

    def hosed(first):
        """Bug, fixed 2026-12-30: a chain bent at rest that fits its curve came home keyed, for each bone landed as long as the
        solve made it, from where Blender's solver starts; and with a constraint, off, on each bone past its first."""
        points = ((-0.2, 0, 0.3), (0, 0.1, 0.8), (0.3, 0.2, 1.3), (0.7, 0.2, 1.35), (1.05, 0.1, 1.25))
        links = armed("Hose", hip=((-0.2, 0, 0), (-0.2, 0, 0.2), None), **{f"hose{at}": (points[at], points[at + 1], f"hose{at - 1}" if at else "hip") for at in range(4)})
        curve = bpy.data.curves.new("Way", "CURVE")
        curve.dimensions = "3D"
        line = curve.splines.new("BEZIER")
        line.bezier_points.add(2)
        for point, place in zip(line.bezier_points, ((-0.2, 0, 0.3), (0.3, 0.2, 1.4), (1.1, 0.1, 1.2))):
            point.co, point.handle_left_type, point.handle_right_type = place, "AUTO", "AUTO"
        way = link("Way", curve)
        keyed(way, "scale", {1: (1.2, 1.2, 1.2) if first else (1, 1, 1), 12: (1.1, 1.1, 1.1), 24: (0.9, 0.9, 0.9)})
        held_by(links["hose3"], "SPLINE_IK", target=way, chain_count=4, y_scale_mode="FIT_CURVE", xz_scale_mode="NONE")

    def read(first):
        """Bug, fixed 2026-12-30: a driver that reads how far two bones stand apart came home reading two empties; and what a
        constraint keeps of its rest, a skin of its bones and an armature of its own place was told where the scene stood."""
        lead, crate = link("lead"), link("crate")
        keyed(lead, "location", {1: (1.5, 0.3, 1.5) if first else (0, 0, 0), 12: (1, 0, 1.7), 24: (0.6, 0.8, 1.2)})
        keyed(lead, "rotation_euler", {1: (0.3, 0.8, 0) if first else (0, 0, 0), 12: (0, 0.4, 0.4), 24: (0.5, 0, -0.9)})
        held_by(crate, "COPY_LOCATION", target=lead, influence=0.5)
        held_by(crate, "COPY_ROTATION", target=lead)
        held_by(link("dog", parent=crate, location=(0.7, 1, 0.2)), "DAMPED_TRACK", target=lead)
        lamp = link("Lamp", bpy.data.lights.new("Lamp", "POINT"))
        keyed(lamp.data, "energy", {1: 80.0 if first else 10.0, 24: 50.0})
        eye = link("Eye", bpy.data.cameras.new("Eye"), location=(0, -4, 1))
        keyed(eye.data, "lens", {1: 80.0 if first else 35.0, 24: 50.0})
        pose = armed("Boom", ram=((0.35, 0.1, 0.15), (0.45, 0.1, 0.35), None), rod=((0.6, 0.1, 0.65), (0.5, 0.1, 0.5), "ram"))
        keyed(pose["ram"], "rotation_euler", {1: (0.4, 0.2, 0) if first else (0, 0, 0), 12: (0.1, 0, 0.5), 24: (-0.4, 0, 0.2)})
        keyed(pose["rod"], "location", {1: (0.3, 0, 0.1) if first else (0, 0, 0), 12: (0.2, 0.1, 0), 24: (-0.1, 0.3, 0.2)})
        boom = pose["ram"].id_data
        keyed(boom, "rotation_euler", {1: (0, 0.3, 0.2) if first else (0, 0, 0), 24: (0, 0, 0.7)})
        worn = sheet("Bellows")
        for bone, weights in (("ram", (1.0, 0.0)), ("rod", (0.0, 1.0))):
            group = worn.vertex_groups.new(name=bone)
            for point in worn.data.vertices:
                group.add([point.index], weights[point.co.x > 0], "REPLACE")
        bent = worn.modifiers.new("Boom", "ARMATURE")
        bent.object = boom
        worn.shape_key_add(name="Basis")
        for name, kind, text in (("squeezed", "LOC_DIFF", "min(max(2 - run * 3, 0), 1)"), ("twisted", "ROTATION_DIFF", "run / 3")):
            key = worn.shape_key_add(name=name, from_mix=False)
            key.data[5].co.z += 0.4 if kind == "LOC_DIFF" else -0.3
            curve = key.driver_add("value")
            run = curve.driver.variables.new()
            run.name, run.type, curve.driver.expression = "run", kind, text
            for end, bone in zip(run.targets, ("ram", "rod")):
                end.id, end.bone_target = boom, bone

    def popping(first):
        """Bug, fixed 2026-12-30: a group that pops in out of next to nothing, and not out of 0, was measured while it is so,
        where singles lose the rig under it: a leg's IK, a part held off what holds it and an aim came home keyed."""
        size, every = 1e-5 if first else 1e-3, link("every")
        keyed(every, "scale", {1: (size,) * 3, 4: (size,) * 3, 6: (1, 1, 1)})
        goal, pole = link("goal", parent=every), link("knee", parent=every, location=(0, -2, 1))
        keyed(goal, "location", {1: (0.1, -0.2, 0.5), 12: (0, 0.3, 0.8), 24: (0.3, -0.5, 0.2)})
        leg = armed("Leg", up=((0, 0, 2), (0, -0.2, 1), None), lo=((0, -0.2, 1), (0, 0, 0), "up"), toe=((0, 0, 0), (0, -0.3, 0), "lo"))
        leg["lo"].id_data.parent = every
        held_by(leg["lo"], "IK", target=goal, pole_target=pole, pole_angle=math.radians(-90), chain_count=2)
        lead = link("lead", parent=every)
        keyed(lead, "location", {1: (1.2, 0.3, 0.3), 12: (1, 0, 1.2), 24: (1.6, 0.8, 0.6)})
        keyed(lead, "rotation_euler", {1: (0.3, 0.8, 0), 12: (0, 0.4, 0.4), 24: (0.5, 0, -0.9)})
        held_by(link("crate", parent=every, location=(0.2, 0.4, 0.1)), "CHILD_OF", target=lead, inverse_matrix=Matrix.Translation((-0.9, 0.1, -0.3)))
        held_by(link("dog", parent=every, location=(2, 1, 0.2)), "DAMPED_TRACK", target=lead)

    # ---- what is held of them
    def played():
        """``{name: [each number it stands at, a frame]}`` of each object, bone and driven or keyed number."""
        out = {}
        for frame in LOOKED:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in bpy.data.objects:
                out.setdefault(obj.name, []).extend(value for row in obj.matrix_world for value in row)
                for bone in obj.pose.bones if obj.pose else ():
                    out.setdefault(f"{obj.name}:{bone.name}", []).extend(value for row in obj.matrix_world @ bone.matrix for value in row)
                if obj.type == "MESH":
                    out.setdefault(f"{obj.name} points", []).extend(value for point in obj.evaluated_get(graph).data.vertices for value in obj.matrix_world @ point.co)
                if obj.type == "LIGHT":
                    out.setdefault(f"{obj.name} watts", []).append(obj.data.energy / 1e3)
                if obj.type == "CAMERA":
                    out.setdefault(f"{obj.name} lens", []).append(obj.data.lens / 1e2)
        return out

    def made():
        """What each object and bone is made of: its constraints, how it takes its parent, how long it is, what it holds of
        its own size, and what each shape key's driver reads."""
        out = {}
        for obj in bpy.data.objects:
            out[obj.name] = obj.type, obj.parent and obj.parent.name, sorted((con.type, con.mute) for con in obj.constraints)
            for bone in obj.pose.bones if obj.pose else ():
                size = None if any("scale" in curve.data_path and f'"{bone.name}"' in curve.data_path for curve in curves(obj)) else tuple(round(size, 3) for size in bone.scale)
                out[f"{obj.name}:{bone.name}"] = round(bone.bone.length, 4), bone.bone.inherit_scale, [(con.type, con.mute) for con in bone.constraints], size
            out[f"{obj.name} keys"] = sorted({(curve.data_path, len(curve.keyframe_points)) for curve in curves(obj)})
        for keys in bpy.data.shape_keys:
            for curve in keys.animation_data.drivers if keys.animation_data else ():
                out[curve.data_path] = [(var.type, [(end.id.name, end.bone_target) for end in var.targets]) for var in curve.driver.variables]
        return out

    def curves(obj):
        """The keys *obj*'s action plays."""
        data = obj.animation_data
        if data is None or data.action is None:
            return []
        return [curve for layer in data.action.layers for strip in layer.strips for bag in strip.channelbags if bag.slot == data.action_slot for curve in bag.fcurves]

    def apart(want, has, near):
        """``{name: how far}`` of each number of *want* and *has* that stands apart."""
        off = {name: max(abs(a - b) for a, b in zip(values, has[name])) if len(has.get(name, ())) == len(values) else "missing" for name, values in want.items()}
        return {name: by if by == "missing" else round(by, 5) for name, by in off.items() if by == "missing" or by > near}

    def said(path):
        """The text of the file *path* but for the frame it opens at, and that frame."""
        with open(path, encoding="utf-8") as file:
            text = file.read()
        clock = re.search(r"(?m)^select -ne :time1;\n(?:\t.*\n)+", text)
        return text.replace(clock.group(), ""), float(re.search(r'"\.o" ([\d.]+)', clock.group()).group(1))

    baked, plan = [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **more):
        result = plan(cls, *args, **more)
        baked.extend((result or {}).get("baked") or ())
        return result

    ptk.RigTransfer.apply = classmethod(told)
    SCENES = {f"{make.__name__}_{word}": (make, first) for make in (taking, stretching, hosed, read, popping) for word, first in (("rested", False), ("midway", True))}
    for name in sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else SCENES:
        make, first = SCENES[name]
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end, scene.render.fps = 1, 24, 24
        make(first)
        bpy.context.view_layer.update()
        truth, parts = played(), made()
        for lap in (1, 2):
            texts = {}
            for at in SENT:
                path = os.path.join(tmp, f"{name}{lap}_{at:g}.ma")
                bpy.context.scene.frame_set(int(at), subframe=at % 1.0)
                del baked[:]
                MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
                check(f"{name}, lap {lap}: sent at {at:g}, no part of its rig is keys that need not be", sorted(set(baked)) == KEYED.get(make.__name__, []), sorted(set(baked)))
                texts[at], opens = said(path)
                check(f"{name}, lap {lap}: sent at {at:g}, it opens there, and the scene still stands there", (opens, bpy.context.scene.frame_current_final) == (at, at), (opens, bpy.context.scene.frame_current_final))
                other = [(a, b) for a, b in zip(texts[SENT[0]].splitlines(), texts[at].splitlines()) if a != b]
                check(f"{name}, lap {lap}: sent at {at:g}, its file says what the one sent at 1 does", texts[at] == texts[SENT[0]], (len(other), other[:2]))
            bpy.ops.wm.read_factory_settings(use_empty=True)
            del baked[:]
            MayaSceneImport().import_scene(path)  # the one sent from its last frame
            check(f"{name}, lap {lap}: home, no part of its rig is keys", not baked, sorted(set(baked)))
            here, home = played(), made()
            check(f"{name}, lap {lap}: home, all of it plays as it did", not apart(truth, here, 2e-4), apart(truth, here, 2e-4))
            check(f"{name}, lap {lap}: home, made of what it was made of", home == parts, {key: (parts.get(key), home.get(key)) for key in {**parts, **home} if parts.get(key) != home.get(key)})
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}=== ({len(lines) - len(failed)}/{len(lines)})")
