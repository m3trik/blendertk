# coding=utf-8
"""The IK chains a Blender rigger makes, all in one scene, there and back twice: long and
short, with limits, stretch and stiffness, in part, faded, over keys of their own, led by a
turning pole angle, by a pole that is switched on and off. Each is live in Maya, its goal and pole leading joints that hold no key of a
bake, stands there where Blender stands it, and comes home as it was, every setting with it. The
few no exact live form exists for are baked in the right place, and said (schema 15.64).

(Maya's own handles, from its side: ``test_maya_scene_trip``, ``test_fold_trip``.)

Run: blender -b --factory-startup --python blendertk/tests/test_ik_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_ik_trip_")
try:
    import bpy
    from mathutils import Vector
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 4, 8, 12, 16, 20, 24)
    #: Where a chain's bones meet: in one plane, off any one plane, bent both ways, a limb.
    FLAT = [(0, 0, 0), (0, -0.5, 1), (0, 0.1, 2), (0, -0.2, 2.8), (0, 0, 3.4)]
    OFF = [(0, 0, 0), (0.1, -0.5, 1), (0.35, 0.1, 2), (-0.1, -0.2, 2.8), (0, 0, 3.4)]
    BOTH = [(0, 0, 0), (0, -0.5, 1), (0, 0.45, 2), (0, 0.1, 2.8), (0, 0, 3.4)]
    KNEE = [(0, 0, 0), (0, -0.4, 1), (0, 0, 2)]
    ONE = [(0, 0, 0), (0, 0, 1)]
    SWUNG = [(0, 0, 0), (0, 0, 0.5), (0, -0.4, 1), (0, 0, 2)]  # a bone toward the goal, then a limb from where that starts
    #: Those with no exact live form in Maya: keys, in the right place.
    BAKED = {"keys_off_the_hinge", "keys_through_straight", "long_over_keys", "pole_switched_over_keys"}
    #: Those each app's own solver bends its own way, so their joints stand apart in Maya.
    APART = {"no_pole", "no_pole_part"}
    #: Blender's solver stops short of a goal much nearer than its one bone is long (0.18
    #: degrees here, whatever the iterations); Maya points straight at it.
    SHORT = {"one_no_pole": 4e-3}

    class Limb:
        """One chain, its goal and its pole moving, and what a rigger does to it."""

        def __init__(self, name, places):
            self.name = name
            self.rig = self.node(name, bpy.data.armatures.new(name))
            bpy.context.view_layer.objects.active = self.rig
            bpy.ops.object.mode_set(mode="EDIT")
            over = None
            for at, (head, tail) in enumerate(zip(places, places[1:])):
                bone = self.rig.data.edit_bones.new(f"{name}_b{at}")
                bone.head, bone.tail, bone.parent, bone.use_connect = head, tail, over, over is not None
                over = bone
            bpy.ops.object.mode_set(mode="OBJECT")
            self.bones = [self.rig.pose.bones[f"{name}_b{at}"] for at in range(len(places) - 1)]
            self.goal, self.pole = self.node(f"{name}_goal"), self.node(f"{name}_pole")
            self.ik = self.bones[-1].constraints.new("IK")
            self.ik.target, self.ik.pole_target = self.goal, self.pole
            self.ik.chain_count, self.ik.iterations, self.ik.pole_angle = len(self.bones), 200, -math.pi / 2
            size = Vector(places[-1]).length / 3.4
            self.keys(self.goal, "location", {1: Vector((0.0, -0.2, 3.2)) * size, 12: Vector((0.6, 0.4, 2.2)) * size, 24: Vector((-0.5, -0.3, 1.2)) * size})
            self.keys(self.pole, "location", {1: (0, -2.5, 1), 24: (1.5, -2.0, 1.4)})
            for bone in self.bones:
                bone.rotation_mode = "XYZ"

        @staticmethod
        def node(name, data=None):
            made = bpy.data.objects.new(name, data)
            bpy.context.scene.collection.objects.link(made)
            return made

        @staticmethod
        def keys(owner, prop, values):
            for frame, value in values.items():
                if prop.startswith("["):
                    owner[prop[2:-2]] = value
                else:
                    setattr(owner, prop, value)
                owner.keyframe_insert(prop, frame=frame)

        def limit(self, at, low, high):
            bone = self.bones[at]
            bone.use_ik_limit_x, bone.ik_min_x, bone.ik_max_x = True, low, high

        def stretch(self):
            for bone in self.bones:
                bone.ik_stretch = 0.1
            self.keys(self.goal, "location", {8: Vector((0, 0, 3.4)) * 1.3})

        def stiff(self):
            self.bones[1].ik_stiffness_x, self.bones[2].lock_ik_x, self.bones[1].lock_ik_y = 0.7, True, True

        def pose(self, flat=False):
            for at, bone in enumerate(self.bones):
                bone.rotation_euler = (0.15 * (at + 1), 0.0 if flat else 0.05 * at, 0.0 if flat else -0.08)

        def part(self, share=0.5):
            self.ik.influence = share

        def fade(self):
            self.keys(self.ik, "influence", {1: 0.0, 12: 1.0, 24: 0.4})

        def driven(self, says):
            self.keys(self.goal, '["mix"]', {1: 0.0, 12: 1.0, 24: 0.4})
            driver = self.ik.driver_add("influence").driver
            driver.type, driver.expression = "SCRIPTED", says
            said = driver.variables.new()
            said.name, said.targets[0].id, said.targets[0].data_path = "m", self.goal, '["mix"]'

        def turn_pole(self):
            self.keys(self.ik, "pole_angle", {1: -1.5, 24: 0.5})

        def own_keys(self, at, turn):
            self.keys(self.bones[at], "rotation_euler", {frame: turn(v) for frame, v in ((1, 0.1), (24, -0.4))})

        def fk(self, knee=lambda v: (2 * v - 0.4, 0.0, 0.0)):
            self.own_keys(0, lambda v: (v, 0.5 * v, 0.7 * v))
            self.own_keys(1, knee)

        def carried(self):
            self.keys(self.rig, "location", {1: (0, 0, 0), 24: (2, 1, 0.5)})
            self.keys(self.rig, "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0.8, -0.3)})
            self.rig.scale = (1.2, 1.2, 1.2)

        def hold(self):
            held = self.bones[1].constraints.new("LIMIT_ROTATION")
            held.owner_space, held.use_limit_x, held.min_x, held.max_x = "LOCAL", True, -0.2, 0.3

        def tail_off(self):
            self.ik.use_tail, self.ik.chain_count = False, len(self.bones) - 1

        def swings(self):
            """Hang the chain under a bone that follows its goal, about a hinge that stretches."""
            held = self.bones[0].constraints.new("DAMPED_TRACK")
            held.target, held.track_axis, self.ik.chain_count = self.goal, "TRACK_Y", len(self.bones) - 1
            for bone in self.bones[1:]:
                bone.ik_stretch = 0.1
            self.bones[-1].lock_ik_y = self.bones[-1].lock_ik_z = True

        def switch_pole(self, by="driver", last=True, named="IK free"):
            """Hold the chain by one of two IKs, the one with a pole and one with none, each muted
            as the other works."""
            free = self.bones[-1].constraints.new("IK")
            free.name, free.target, free.chain_count, free.iterations = named, self.goal, self.ik.chain_count, self.ik.iterations
            if last:  # the one with the pole after it
                self.bones[-1].constraints.move(1, 0)
            free, self.ik = (self.bones[-1].constraints[name] for name in (named, "IK"))  # each moved in its list
            if by == "key":
                for con, on in ((free, True), (self.ik, False)):
                    self.keys(con, "mute", {1: not on, 8: on, 16: not on})
                return
            self.keys(self.goal, '["pole"]', {1: 0.0, 8: 0.7, 16: 0.2} if by == "test" else {1: False, 8: True, 16: False})
            for con, says, shape in ((free, "p > 0.5" if by == "test" else "p", (0.0, 1.0)), (self.ik, "p <= 0.5" if by == "test" else "1 - p", (1.0, -1.0))):
                curve = con.driver_add("mute")
                said = curve.driver.variables.new()
                said.name, said.targets[0].id, said.targets[0].data_path = "p", self.goal, '["pole"]'
                curve.driver.type, curve.driver.expression = by if by == "SUM" else "SCRIPTED", says
                if by == "SUM":  # the variable as it is, bent by the curve: how Rigify says it
                    bent = curve.modifiers.new("GENERATOR") if not curve.modifiers else curve.modifiers[0]
                    bent.mode, bent.poly_order, bent.coefficients = "POLYNOMIAL", 1, shape

        def switched(self):
            """Beside the chain, one a hand turns, and one that copies either, whole: a switch
            between the two, the way of a rig's limbs. The goal ends at the chain's own tip."""
            count, places = len(self.bones), [bone.bone.head_local.copy() for bone in self.bones] + [self.bones[-1].bone.tail_local.copy()]
            bpy.context.view_layer.objects.active = self.rig
            bpy.ops.object.mode_set(mode="EDIT")
            for chain in (1, 2):
                over = None
                for at, (head, tail) in enumerate(zip(places, places[1:])):
                    bone = self.rig.data.edit_bones.new(f"{self.name}_b{chain * count + at}")
                    bone.head, bone.tail, bone.parent, bone.use_connect = head, tail, over, over is not None
                    over = bone
            bpy.ops.object.mode_set(mode="OBJECT")
            of = [self.rig.pose.bones[f"{self.name}_b{at}"] for at in range(3 * count)]
            self.bones = of[:count]
            self.ik = self.bones[-1].constraints[0]
            for bone in of[count:]:
                bone.rotation_mode = "XYZ"
            self.keys(self.goal, '["mix"]', {1: 1.0, 12: 1.0, 24: 0.4})
            self.keys(self.goal, "location", {24: places[-1]})
            for at in range(count):
                self.keys(of[count + at], "rotation_euler", {1: (0.1, 0.0, 0.2), 24: (0.5, 0.1 * at, -0.3)})
                for source in (of[count + at], of[at]):
                    con = of[2 * count + at].constraints.new("COPY_TRANSFORMS")
                    con.target, con.subtarget = self.rig, source.name
                driver = con.driver_add("influence").driver
                said = driver.variables.new()
                driver.type, said.name, said.targets[0].id, said.targets[0].data_path = "AVERAGE", "m", self.goal, '["mix"]'

        def settle(self, **settings):
            for name, value in settings.items():
                setattr(self.ik, name, value)

    def set_all(limb):
        limb.limit(1, -0.3, 1.2)
        limb.bones[2].ik_stretch, limb.bones[0].ik_stretch = 0.1, 0.05
        limb.bones[3].ik_stiffness_x, limb.bones[3].lock_ik_z = 0.5, True

    #: Each limb by its name: its bones' places, and what is done to it.
    LIMBS = {
        # a long chain, which Maya's own solvers bend otherwise
        "long": (OFF,),
        "both_ways": (BOTH,),
        "limits": (FLAT, lambda x: x.limit(1, -0.3, 1.2), lambda x: x.limit(2, -0.5, 0.4)),
        "first_limited": (FLAT, lambda x: x.limit(0, -0.2, 0.3)),
        "stretches": (FLAT, Limb.stretch),
        # Bug, fixed 2026-12-23: what an IK stretches was taken for a size that shears, and the
        # copies of a switch came home each in three parts.
        "switched": (FLAT, Limb.switched, Limb.stretch),
        "stiff": (FLAT, Limb.stiff),
        "set_all": (OFF, set_all),
        "pole_turns": (OFF, Limb.turn_pole),
        "carried": (OFF, Limb.carried),
        "posed": (OFF, Limb.pose),
        "part": (OFF, Limb.pose, Limb.part),
        "part_stretches": (FLAT, Limb.pose, Limb.part, Limb.stretch),
        "fades": (OFF, Limb.pose, Limb.fade),
        "fades_and_turns": (OFF, Limb.pose, Limb.fade, Limb.turn_pole),
        "share_driven": (OFF, Limb.pose, lambda x: x.driven("m")),
        "share_by_math": (OFF, Limb.pose, lambda x: x.driven("m * 0.5 + 0.2")),
        "first_keyed": (FLAT, Limb.fade, lambda x: x.own_keys(0, lambda v: (v, 0.1 * v, 0.2 * v))),
        "tail_off": (FLAT, Limb.tail_off),
        "to_the_root": (FLAT, lambda x: x.settle(chain_count=0)),
        "one_held": (OFF, Limb.hold),
        "under_a_bone": (OFF, lambda x: x.settle(chain_count=3), lambda x: x.own_keys(0, lambda v: (v, 0.4 * v, 0.2 * v))),
        "long_over_keys": (OFF, Limb.fade, *(lambda x, at=at: x.own_keys(at, lambda v: (v * (at + 1), 0.1 * v, 0.2 * v)) for at in range(4))),
        # a limb of two bones, Maya's own IK handle
        "limb": (KNEE,),
        "limb_limited": (KNEE, Limb.pose, lambda x: x.limit(1, 0.1, 1.2)),
        "limb_stretches": (KNEE, Limb.stretch),
        "limb_switched": (KNEE, Limb.switched, Limb.stretch),
        "limb_under_a_bone": ([(0, 0, -1), *KNEE], lambda x: x.settle(chain_count=2), lambda x: x.own_keys(0, lambda v: (v, 0.4 * v, 0.2 * v))),
        "limb_settings": (KNEE, lambda x: x.settle(iterations=37, weight=0.8, chain_count=0)),
        "limb_tail_off": (FLAT, lambda x: x.settle(use_tail=False, chain_count=2)),
        "limb_part": (KNEE, Limb.pose, Limb.part),
        "limb_part_flat": (KNEE, lambda x: x.pose(flat=True), Limb.part),
        "limb_fades": (KNEE, Limb.pose, Limb.fade),
        "limb_driven": (KNEE, Limb.pose, lambda x: x.driven("m")),
        "limb_by_math": (KNEE, Limb.pose, lambda x: x.driven("m * 0.5 + 0.2")),
        "limb_pole_turns": (KNEE, Limb.turn_pole),
        "limb_all_moves": (KNEE, Limb.pose, Limb.fade, Limb.turn_pole),
        "ik_fk": (KNEE, Limb.fade, Limb.fk),
        "ik_over_fk": (KNEE, Limb.fk),
        "keys_off_the_hinge": (KNEE, Limb.fade, lambda x: x.fk(lambda v: (2 * v - 0.4, 0.3 * v, 0.0))),
        "keys_through_straight": (KNEE, Limb.fade, lambda x: x.fk(lambda v: (2 * v + 0.9, 0.0, 0.0))),
        # one bone, which only points and rolls: an aim
        "one": (ONE,),
        "one_leaning": ([(0, 0, 0), (0.2, -0.3, 0.9)], lambda x: x.settle(iterations=37)),
        "one_pole_turns": (ONE, Limb.turn_pole),
        "one_fades": (ONE, Limb.pose, Limb.fade),
        "one_over_keys": (ONE, Limb.fade, lambda x: x.own_keys(0, lambda v: (v, 0.4 * v, 0.2 * v))),
        "one_limited": (ONE, lambda x: x.limit(0, -0.3, 0.4)),
        "one_stretches": (ONE, Limb.stretch),
        "one_no_pole": (ONE, lambda x: x.settle(pole_target=None, pole_angle=0.0)),
        "one_under_a_bone": ([(0, 0, -1), *ONE], lambda x: x.settle(chain_count=1), lambda x: x.own_keys(0, lambda v: (v, 0.4 * v, 0.2 * v))),
        # one IK with a pole and one with none, each muted as the other works
        "pole_switched": (SWUNG, Limb.swings, Limb.switch_pole),
        "pole_switched_by_curve": (SWUNG, Limb.swings, lambda x: x.switch_pole("SUM")),
        "pole_switched_by_keys": (SWUNG, Limb.swings, lambda x: x.switch_pole("key")),
        "pole_switched_by_test": (SWUNG, Limb.swings, lambda x: x.switch_pole("test")),
        "pole_switched_in_brackets": (SWUNG, Limb.swings, lambda x: x.switch_pole(named="IK [free]")),
        "pole_switched_first": (SWUNG, Limb.swings, lambda x: x.switch_pole(last=False)),
        "pole_switched_over_keys": (SWUNG, Limb.swings, Limb.switch_pole, lambda x: x.own_keys(1, lambda v: (0.0, v, 0.0))),
        "no_pole": (FLAT, lambda x: x.settle(pole_target=None, pole_angle=0.0), lambda x: x.limit(1, -0.3, 1.2)),
        "no_pole_part": (KNEE, lambda x: x.settle(pole_target=None, pole_angle=0.0), Limb.pose, Limb.part),
    }

    def curves(owner):
        held = owner.animation_data.action if owner.animation_data else None
        return [curve for layer in (held.layers if held else ()) for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves]

    def plays():
        """Each bone's place, turn and size in the world at each frame."""
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            for name in LIMBS:
                rig = bpy.data.objects[name].evaluated_get(deps)
                for bone in rig.pose.bones:
                    out[frame, bone.name] = [v for row in rig.matrix_world @ bone.matrix for v in row]
        return out

    SETTINGS = {
        "bone": ("ik_stretch", "ik_stiffness_x", "lock_ik_x", "lock_ik_y", "lock_ik_z", "use_ik_limit_x", "ik_min_x", "ik_max_x"),
        "constraint": ("chain_count", "iterations", "use_stretch", "use_tail", "use_rotation", "pole_angle", "influence", "mute", "weight", "min_x", "max_x"),
    }

    def rounded(value):
        return round(value, 4) + 0.0 if isinstance(value, float) else value

    def made(name):
        """All of a limb a rigger set: its bones' rests, poses, IK and constraints, its keys."""
        rig, out = bpy.data.objects[name], {}
        keyed = {curve.data_path for curve in curves(rig)}
        for bone in rig.pose.bones:
            out[bone.name] = {what: rounded(getattr(bone, what)) for what in SETTINGS["bone"]}
            out[bone.name]["joined"] = bone.bone.use_connect
            out[bone.name]["given"] = sorted(bone.keys())
            out[bone.name]["rest"] = [round(v, 3) + 0.0 for row in bone.bone.matrix_local for v in row]
            if not any(bone.name in path and "constraints" not in path for path in keyed):
                out[bone.name]["own"] = [round(v, 3) + 0.0 for row in bone.matrix_basis for v in row]
            for held in bone.constraints:
                moved = {path.rsplit(".", 1)[-1] for path in keyed if path.startswith(held.path_from_id())}
                out[bone.name][f"{held.type}.{held.name}"] = {what: rounded(getattr(held, what)) for what in SETTINGS["constraint"] if hasattr(held, what) and what not in moved}
        drivers = rig.animation_data.drivers if rig.animation_data else ()
        out["keys"] = sorted((c.data_path, c.array_index, [tuple(map(rounded, key.co)) for key in c.keyframe_points]) for c in curves(rig))
        out["drivers"] = sorted((d.data_path, len(d.driver.variables)) for d in drivers)
        return out

    def names():
        return sorted(obj.name for obj in bpy.data.objects)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    for name, (places, *steps) in LIMBS.items():
        limb = Limb(name, places)
        for step in steps:
            step(limb)
    if os.environ.get("BTK_KEEP"):
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(os.environ["BTK_KEEP"], "ik_trip.blend"))
    played, was, stood = plays(), {name: made(name) for name in LIMBS}, names()
    live = [name for name in LIMBS if name not in BAKED]

    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        check(f"{trip} trip: what a chain's bend is told on is gone", names() == stood, sorted(set(names()) ^ set(stood)))
        if os.environ.get("BTK_KEEP"):
            shutil.copy(path, os.path.join(os.environ["BTK_KEEP"], f"ik_trip_{trip}.ma"))
        ma = ptk.MaText.load(path)
        scene = ptk.MaTextScene(ma)
        joints = {node.name: node for node in ma.nodes.values() if node.type == "joint"}
        keyed = {}  # by more keys than anyone set here: one still key holds the pose beneath a handle
        for name, joint in joints.items():
            limb = name.rsplit("_b", 1)[0]
            for plug, (uid, _out) in joint.sources.items():
                if plug.startswith("rotate") and ma.nodes[uid].type.startswith("animCurveT") and len(scene.keys(ma.nodes[uid])) > 2:
                    keyed.setdefault(limb, set()).add(name)
        check(f"{trip} trip: no joint of a live chain is baked", not set(keyed) & set(live), {k: sorted(v) for k, v in keyed.items() if k in live})
        check(f"{trip} trip: one with no exact live form is keyed", BAKED <= set(keyed), sorted(BAKED - set(keyed)))
        values, off = ptk.MaEval(ma), {}
        for frame in FRAMES:
            values.go(frame)
            for name, joint in joints.items():
                limb = name.rsplit("_b", 1)[0]
                if (frame, name) in played and limb not in APART:
                    at, told = values.world(joint), played[frame, name]
                    far = math.dist((at[12] / 100, -at[14] / 100, at[13] / 100), (told[3], told[7], told[11]))
                    # a joint's X runs along its bone (the bone's Y), its Y is the bone's X
                    for row, column in ((0, 1), (4, 0)):
                        along = Vector((at[row], -at[row + 2], at[row + 1])).normalized()
                        far = ptk.RigVerify.worst((far, (along - Vector((told[column], told[4 + column], told[8 + column])).normalized()).length))
                    off[limb] = max(off.get(limb, 0.0), far)
        check(f"{trip} trip: each stands in Maya where it stood", len(off) == len(LIMBS) - len(APART) and all(v < SHORT.get(k, 3e-3) for k, v in off.items()), {k: round(v, 5) for k, v in off.items() if not v < 3e-3})

        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        now = plays()
        off = {}
        for (frame, name), told in played.items():
            limb = name.rsplit("_b", 1)[0]
            off[limb] = max(off.get(limb, 0.0), ptk.RigVerify.worst(abs(a - b) for a, b in zip(told, now[frame, name])))
        check(f"{trip} trip: and plays at home as it did", ptk.RigVerify.worst(off.values()) < 1e-3, {k: round(v, 5) for k, v in off.items() if not v < 1e-3})
        for name in live:
            got = made(name)
            check(f"{trip} trip: {name} is the chain it was", got == was[name], {k: ({w: (v.get(w), got.get(k, {}).get(w)) for w in {**v, **got.get(k, {})} if v.get(w) != got.get(k, {}).get(w)} if isinstance(v, dict) else (v, got.get(k))) for k, v in was[name].items() if got.get(k) != v})
        check(f"{trip} trip: nothing stands beside them", names() == stood, sorted(set(names()) ^ set(stood)))
except Exception:
    lines.append("FAIL the test itself -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if passed == len(lines) else 1)
