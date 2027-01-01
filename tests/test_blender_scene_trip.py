# !/usr/bin/python
# coding=utf-8
"""A scene as a person makes it in Blender goes to Maya and back, twice: the save leaves the open
scene as it was, the file plays what Blender plays, and what comes home is the same objects,
under the same parents, with the same bones, properties and constraints, playing the same.

A scene is a function here (:func:`scene`), a new bug one more, its docstring the bug. The
counterpart of ``test_maya_scene_trip.py``, whose scenes Maya wrote.

Run: blender -b --factory-startup --python blendertk/tests/test_blender_scene_trip.py [-- stashed ...]
"""

import itertools
import math
import os
import re
import random
import shutil
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
sys.path.insert(0, os.path.join(ROOT, "pythontk", "tests"))

lines, SCENES = [], {}
FRAMES = (1, 5, 10, 14, 24)
QUARTERS = tuple(1 + step / 4 for step in range(93))  # and between them
NORMAL = 20  # how much wider a normal is held than a place: Blender keeps one of a person's own in 16 bits
#: How far, on a curve a few meters long, Blender's straight steps stand off the curve itself, which
#: Maya runs down.
CHORDS = 1.1e-2
#: Four bones, the last beside the chain: ``(name, head, tail, parent, roll)``.
CHAIN = (("a", (0, 0, 0), (0, 0, 1), None, 0.3), ("b", (0, 0, 1), (0.2, 0, 1.8), "a", -0.7), ("c", (0.2, 0, 1.8), (0.3, 0.4, 2.4), "b", 1.9), ("side", (0.5, 0, 1), (1.2, 0.1, 1), "a", 0.2))


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


def scene(baked=(), meshes=(), frames=FRAMES, idle=(), free=(), near=2e-3, sampled=(), given_up=(), moved=None):
    """A scene to send, by its function's name; *baked* names what no form of Maya's plays, so
    that it arrives keyed, *meshes* the objects of a kind Maya has not, each the mesh it draws
    there, *frames* where it is looked at, *idle* the channels whose keys play nothing, which
    stay behind, and the save says so, and *free* what plays otherwise there by nature: the bones
    within a chain no pole holds, which each app's solver bends its own way. *near* is how far, in meters, Maya may play a place
    off Blender's, *sampled* the channels of a driver no node there works out: a key a frame, and
    *given_up* what Maya's form of it was found not to play, so that it arrives keyed too, and the save names it.
    *moved*: the controls a hand moves at home, ``{"rig:bone" or "object": by how much, 'object["a number"]': by how much}``."""

    def wrap(make):
        SCENES[make.__name__] = make, baked, meshes, frames, idle, free, near, sampled, given_up, moved or {}
        return make

    return wrap


def link(name, data=None, **settings):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    for setting, value in settings.items():
        setattr(obj, setting, value)
    return obj


def paint(name, color, rough=0.3):
    """A material a person made: one color, one roughness."""
    material = bpy.data.materials.new(name)
    surface = MatUtils.get_node_tree(material, create=True).nodes["Principled BSDF"]
    surface.inputs["Base Color"].default_value, surface.inputs["Roughness"].default_value = (*color, 1.0), rough
    return material


#: What of Blender's own lists (:func:`kinds`) no scene here has, and what holds it, or why nothing can.
ELSEWHERE = {
    **dict.fromkeys(("CAMERA_SOLVER", "FOLLOW_TRACK", "OBJECT_SOLVER"), "a tracked movie clip plays it, which no scene can be made with"),
    "TRANSFORM_CACHE": "a file of poses plays it",
    "GEOMETRY_ATTRIBUTE": "test_rivet_trip.py",
    **dict.fromkeys(("VERTEX", "VERTEX_3"), "keyed there: test_left_out.py"),
}


def kinds():
    """``{a list of Blender's a rig is made by: (each kind in it, those the open scene has)}``: a kind a later
    Blender adds is asked for by this too."""
    out = {}

    def has(owner, setting):
        named = next(kind.__name__ for kind in type(owner).__mro__[::-1] if setting in getattr(getattr(kind, "bl_rna", None), "properties", ()))
        every, here = out.setdefault(f"{named}.{setting}", ([item.identifier for item in owner.bl_rna.properties[setting].enum_items], set()))
        here.add(getattr(owner, setting))

    for owner in (owner for obj in bpy.data.objects for owner in (obj, *(obj.pose.bones if obj.pose else ()))):
        has(owner, "rotation_mode")
        has(owner, "parent_type") if isinstance(owner, bpy.types.Object) else has(owner.bone, "inherit_scale")
        for constraint in owner.constraints:
            has(constraint, "type")
    for driver in (curve.driver for block in bpy.data.user_map() for curve in getattr(getattr(block, "animation_data", None), "drivers", ())):
        has(driver, "type")
        for variable in driver.variables:
            has(variable, "type")
            if variable.type == "TRANSFORMS":
                has(variable.targets[0], "transform_type")
                has(variable.targets[0], "transform_space")
    return out


def sheet(name, count=3, size=1.0, **settings):
    """A mesh of *count* by *count* faces, not flat, so no two ways to turn it look alike."""
    mesh, row = bpy.data.meshes.new(name), count + 1
    points = [(size * (x / count - 0.5), size * (y / count - 0.5), 0.1 * math.sin(x) * math.cos(1.3 * y)) for y in range(row) for x in range(row)]
    mesh.from_pydata(points, [], [(at, at + 1, at + row + 1, at + row) for y in range(count) for at in range(y * row, y * row + count)])
    return link(name, mesh, **settings)


def rig(name, **settings):
    """An armature of :data:`CHAIN`, each bone of the chain turned by keys."""
    from mathutils import Quaternion, Vector

    obj = link(name, bpy.data.armatures.new(name), **settings)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    for bone, head, tail, parent, roll in CHAIN:
        made = obj.data.edit_bones.new(bone)
        made.head, made.tail, made.roll = head, tail, roll
        if parent:
            made.parent = obj.data.edit_bones[parent]
            made.use_connect = Vector(head) == Vector(obj.data.edit_bones[parent].tail)
    bpy.ops.object.mode_set(mode="OBJECT")
    for at, bone in enumerate("ab"):
        axis = Vector((0.3 + at, 1, 0.5 - at)).normalized()
        keyed(obj.pose.bones[bone], "rotation_quaternion", {1: Quaternion(), 12: Quaternion(axis, 0.6), 24: Quaternion((0, 0, 1), -0.6)})
    return obj


def bind(mesh, armature):
    """*mesh* bound to the bones of *armature*, each point to them all by how near they are."""
    bpy.context.view_layer.update()
    within = armature.matrix_world.inverted() @ mesh.matrix_world
    groups = {bone: mesh.vertex_groups.new(name=bone.name) for bone in armature.data.bones}
    for vertex in mesh.data.vertices:
        near = {bone: 1.0 / ((within @ vertex.co - (bone.head_local + bone.tail_local) / 2).length + 0.05) ** 4 for bone in groups}
        for bone, weight in near.items():
            groups[bone].add([vertex.index], weight / sum(near.values()), "REPLACE")
    mesh.modifiers.new("Armature", "ARMATURE").object = armature


def under(obj, parent):
    """*obj* hung on *parent* where it stands."""
    bpy.context.view_layer.update()
    obj.parent, obj.matrix_parent_inverse = parent, parent.matrix_world.inverted()


def on_bone(obj, armature, bone):
    """*obj* hung on *bone* of *armature* where it stands."""
    bpy.context.view_layer.update()
    stood = obj.matrix_world.copy()
    obj.parent, obj.parent_type, obj.parent_bone = armature, "BONE", bone
    bpy.context.view_layer.update()
    obj.matrix_world = stood


def keyed(owner, path, values):
    for frame, value in values.items():
        if path.startswith('["'):
            owner[path[2:-2]] = value
        else:
            setattr(owner, path, value)
        owner.keyframe_insert(path, frame=frame)


def held_by(owner, kind, **settings):
    con = owner.constraints.new(kind)
    for setting, value in settings.items():
        setattr(con, setting, value)
    return con


def driven(owner, path, expression, index=-1, **reads):
    """*owner*'s *path* driven by *expression* of *reads*: ``{name: (what holds it, its path)}``,
    or of a bone, ``(the armature, the bone, which number of its place)``. The driver's curve."""
    curve = owner.driver_add(path, index)
    for name, (held, *at) in reads.items():
        variable = curve.driver.variables.new()
        variable.name, variable.type = name, "TRANSFORMS" if len(at) == 2 else "SINGLE_PROP"
        target = variable.targets[0]
        if len(at) == 1:
            target.id_type = held.id_type
            target.id, target.data_path = held, at[0]
        else:
            target.id, target.transform_space = held, "LOCAL_SPACE"
            target.bone_target, target.transform_type = at
    curve.driver.expression = expression
    return curve


def shaped(obj, *names):
    """The shape keys of *obj* called *names*, each lifting a point of its own."""
    obj.shape_key_add(name="Basis")
    out = [obj.shape_key_add(name=name, from_mix=False) for name in names]
    for at, key in enumerate(out):
        key.data[min(5, len(key.data) - 2) + at].co.z += 0.4 + 0.1 * at
        key.data[at].co.x += 0.1
    return out


def control(**values):
    """An empty that holds a property for each of *values*, its keys."""
    held = link("control")
    for name, keys in values.items():
        keyed(held, f'["{name}"]', keys)
    return held


def curved(curve, *points, straight=False):
    """*curve* of a driver laid through *points*; one that is *straight* goes on past them."""
    curve.keyframe_points.clear()
    curve.extrapolation = "LINEAR" if straight else "CONSTANT"  # set after, it takes the new ones, all at 0 yet, for one
    curve.keyframe_points.add(len(points))
    for key, point in zip(curve.keyframe_points, points):
        key.co, key.interpolation = point, "LINEAR" if straight else "BEZIER"
        key.handle_left_type = key.handle_right_type = "AUTO_CLAMPED"
    curve.update()


def boned(armature, **bones):
    """*armature* with *bones* added: ``{name: (head, tail, its parent or None)}``."""
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (head, tail, parent) in bones.items():
        made = armature.data.edit_bones.new(name)
        made.head, made.tail, made.parent = head, tail, armature.data.edit_bones.get(parent or "")
    bpy.ops.object.mode_set(mode="OBJECT")
    return armature.pose.bones


def ridden(con):
    """What each target of the *Armature* constraint *con* names, and how much it weighs; nothing of any other."""
    return tuple((held.target and held.target.name, held.subtarget, round(held.weight, 5)) for held in getattr(con, "targets", ()))


def unkeyed(armature):
    """*armature* with no keys, its bones turned by angles."""
    armature.animation_data_clear()
    for bone in armature.pose.bones:
        bone.rotation_mode, bone.rotation_quaternion = "XYZ", (1, 0, 0, 0)
    return armature


def stash(obj):
    """*obj*'s action in a muted track of its own, as Blender's Stash leaves it."""
    data = obj.animation_data
    action, slot, data.action = data.action, data.action_slot, None
    track = data.nla_tracks.new()
    strip = track.strips.new("stashed", 1, action)
    strip.action_slot, track.mute = slot, True


@scene()
def stashed():
    """Bug, fixed 2026-12-24: what only a muted NLA track keys (Stash, Push Down) was set to its
    defaults, in the file and in the open scene."""
    cube = sheet("cube")
    keyed(cube, "location", {1: (0, 7, 0), 24: (2, 7, 0)})
    stash(cube)
    cube.location = (0, 3, 0)
    posed = rig("Posed")
    stash(posed)
    posed.pose.bones["b"].rotation_quaternion = (0.8, 0.6, 0, 0)
    posed.pose.bones["a"].rotation_quaternion = (0.6, 0, 0.8, 0)


@scene()
def grouped():
    """Bug, fixed 2026-12-24: a rig and its mesh side by side under one group came home as an
    armature made of the group, the rig a bone of it; bound while the group stood elsewhere, too."""
    for at, moved in enumerate((False, True)):
        group = link(f"Hero{at}_GRP", location=(3 * at, 0, 0))
        hero, body = rig(f"Hero{at}", location=group.location), sheet(f"Body{at}", size=2.0, location=(3 * at, 0, 1), rotation_euler=(1.5, 0, 0))
        under(hero, group)
        bind(body, hero)
        under(body, group)
        keyed(group, "location", {1: (3 * at + moved, 0, 0), 24: (3 * at + 1, 1, 0)})


@scene(idle=('Limbed.pose.bones["a"].rotation_quaternion',))
def limits_that_move():
    """Bug, fixed 2026-12-24: a limit whose bound or influence is keyed or driven was stated as
    one that stands still."""
    for at, (name, setting, values) in enumerate((("bound", "max_z", {1: 1.0, 24: 0.2}), ("fade", "influence", {1: 1.0, 24: 0.0}))):
        cube = sheet(name)
        keyed(cube, "location", {1: (at, 0, 0), 12: (at, 0, 2), 24: (at, 0, 2)})
        keyed(held_by(cube, "LIMIT_LOCATION", use_max_z=True, max_z=1.0), setting, values)
    limbed = rig("Limbed", location=(4, 0, 0))
    limbed.pose.bones["a"].rotation_mode = "XYZ"
    keyed(limbed.pose.bones["a"], "rotation_euler", {1: (0, 0, 0), 24: (1, 0, 0)})
    held_by(limbed.pose.bones["a"], "LIMIT_ROTATION", owner_space="LOCAL", use_limit_x=True)
    driver = limbed.driver_add('pose.bones["a"].constraints["Limit Rotation"].max_x').driver
    read = driver.variables.new()
    read.targets[0].id, read.targets[0].data_path, driver.expression = bpy.data.objects["fade"], "location.z", f"{read.name} * 0.2"


#: ``{a name: (what a limit holds, the axis, which ends each limit of it has, what plays its least past its most)}``,
#: each held here to the end that Maya's own limits would not hold it to on a bone, but the ``_as`` ones, which those hold.
CROSSING = {
    "turn": ("rotation", 0, ("min max",), "keys"), "turn_led": ("rotation", 1, ("min max",), "led"), "turn_still": ("rotation", 0, ("min max",), ""), "turn_as": ("rotation", 2, ("min max",), "led"),
    "turn_two": ("rotation", 2, ("min", "max"), "keys"), "turn_late": ("rotation", 0, ("max", "min"), "keys"), "place_late": ("location", 0, ("max", "min"), "led"), "place_as": ("location", 0, ("min max",), "keys"),
    "place_back": ("location", 2, ("min max",), "keys"), "size_late": ("scale", 1, ("max", "min"), "keys"), "size_as": ("scale", 0, ("min max",), "led"),
}  # fmt: skip


@scene()
def limits_that_cross():
    """Bug, fixed 2026-12-30: a limit whose least goes past its most was held in Maya to the most whatever held it here
    (one *Limit Rotation*, or the later of two, to its least), or left off with its keys as set: up to 156 cm off."""
    lead = link("lead")
    keyed(lead, "location", {1: (-1, 0, 0), 24: (2, 0, 0)})
    arm = unkeyed(rig("Crossed", location=(0, 4, 0)))
    slants = {name: 0.0 if what == "location" else 0.3 for name, (what, *_how) in CROSSING.items()}  # a slider's is none of its own
    bones = boned(arm, **{name: ((at, 0, 2), (at + slant, slant / 2, 2.5), None) for at, (name, slant) in enumerate(slants.items())})
    for at, (name, (what, axis, limits, by)) in enumerate(CROSSING.items()):
        bone = bones[name]
        bone.rotation_mode = "XYZ"
        for owner in (bone, *([sheet(f"{name}_held", location=(at, 0, 0))] if name != "turn_two" else ())):
            path, x = {"rotation": "rotation_euler"}.get(what, what), "xyz"[axis]
            most, far = {"rotation": (0.4, 1.2), "location": (1.0, 3.0), "scale": (1.2, 2.6)}[what]
            keyed(owner, path, {frame: [value if index == axis else start for index, start in enumerate(getattr(owner, path))] for frame, value in ((1, float(what == "scale")), (24, far))})
            for ends in limits:
                con = held_by(owner, f"LIMIT_{what.upper()}", use_transform_limit=True, owner_space="LOCAL" if owner == bone else "WORLD", **{f"min_{x}": 0.2 if what == "scale" else -most, f"max_{x}": most})
                for end in ends.split():
                    setattr(con, f"use_limit_{x}" if what == "rotation" else f"use_{end}_{x}", True)
                if what == "rotation" and "max" not in ends:
                    setattr(con, f"max_{x}", math.pi)
                elif what == "rotation" and "min" not in ends:
                    setattr(con, f"min_{x}", -math.pi)
                if "min" not in ends:
                    continue
                if by == "keys":
                    keyed(con, f"min_{x}", {1: 0.2 if what == "scale" else -most, 24: 2 * most})
                elif by == "led":
                    driven(con, f"min_{x}", f"lead * {most}", lead=(lead, "location.x"))
                else:
                    setattr(con, f"min_{x}", 2 * most)


@scene()
def switches_on_slopes():
    """Bug, fixed 2026-12-30: a switch or a choice keyed on a slope, which Blender holds from key to key, came to the
    next in Maya where the slope is half way there, and what a rig reads of it with it."""
    lead, arm = link("lead"), unkeyed(rig("Switched", location=(0, 4, 0)))
    bone = arm.pose.bones["a"]
    for at, owner in enumerate((lead, bone)):
        values = {"on": {1: False, 8: True, 17: False, 24: False}, "pick": {1: 0, 9: 2, 24: 1}, "count": {1: 0, 8: 4, 23: -3}}
        for row, (name, told) in enumerate(values.items()):
            owner[name] = told[1]
            if name == "pick":
                owner.id_properties_ui(name).update(items=[(word, word, "", number) for number, word in enumerate(("none", "left", "right"))])
            keyed(owner, f'["{name}"]', told)
            path = f'["{name}"]' if owner == lead else f'pose.bones["a"]["{name}"]'
            curve = next(fc for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path == path)
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
            driven(sheet(f"{name}_{at}", location=(0, 2 * at, 2 * row)), "location", "led + 1", 0, led=(owner.id_data, path))


@scene()
def past_their_ends():
    """Bug, fixed 2026-12-30: what plays a property goes past its ends, where Blender holds it: Maya, which holds a
    value a person sets and none that keys or a wire give, played it on. A soft end holds nothing in either."""
    lead, arm = link("lead"), unkeyed(rig("Ended", location=(0, 6, 0)))
    keyed(lead, "location", {1: (0, 0, 0), 12: (0, 0, 1.6), 24: (0, 0, -0.7)})
    for at, owner in enumerate((link("dial"), arm.pose.bones["a"])):
        stem = "" if at == 0 else 'pose.bones["a"]'
        ends = {"over": (0.5, {"min": 0.0, "max": 1.0}), "top": (0.5, {"max": 1.0}), "soft": (0.5, {"soft_min": 0.0, "soft_max": 1.0}), "whole": (1, {"min": 0, "max": 3})}
        ends.update({name: (0.25, {"min": 0.0, "max": 1.0}) for name in ("led", "bent", "within")})
        for name, (value, said) in ends.items():
            owner[name] = value
            owner.id_properties_ui(name).update(**said)
        owner["three"] = [0.5, 0.5, 0.5]
        owner.id_properties_ui("three").update(min=0.0, max=1.0)
        for name in ("over", "top", "soft"):
            keyed(owner, f'["{name}"]', {1: 0.5, 12: 1.25, 24: -0.25})
        keyed(owner, '["whole"]', {1: 1, 12: 5, 24: -2})
        keyed(owner, '["three"]', {1: (0.5, 0.5, 0.5), 12: (0.5, 1.75, 0.25), 24: (0.5, -0.5, 1.5)})
        driven(owner, '["led"]', "z", z=(lead, "location.z"))
        curved(driven(owner, '["bent"]', "z", z=(lead, "location.z")), (-1.0, -0.5), (0.0, 0.25), (2.0, 1.5))
        driven(owner, '["within"]', "min(max(z, 0.0), 1.0)", z=(lead, "location.z"))
        for row, name in enumerate((*ends, "three")):
            path = f'{stem}["{name}"]' + "[1]" * (name == "three")
            driven(sheet(f"{name}_{at}", location=(0, 2 * at, 2 * row)), "location", "led + 1", 0, led=(owner.id_data, path))


@scene()
def limits_of_a_quaternion():
    """Bug, fixed 2026-12-24: a bone turned by a quaternion was held within its limits in Maya's
    order, not in the one Blender's limit reads it in."""
    from mathutils import Euler

    for at, (order, sides) in enumerate((("AUTO", "xyz"), ("YZX", "xz"), ("AUTO", "x"))):
        held = rig(f"Limits{at}", location=(3 * at, 0, 0))
        turns = {1: (0, 0, 0), 12: (0.9, 0.4, -0.7), 24: (-0.8, -0.5, 0.6)}
        keyed(held.pose.bones["a"], "rotation_quaternion", {frame: Euler(turn).to_quaternion() for frame, turn in turns.items()})
        settings = {f"{word}_{x}": value for x, most in zip(sides, (0.3, 0.2, 0.4)) for word, value in (("use_limit", True), ("min", -most), ("max", most))}
        held_by(held.pose.bones["a"], "LIMIT_ROTATION", owner_space="LOCAL", euler_order=order, **settings)


@scene()
def uneven():
    """Bug, fixed 2026-12-24: a mesh skinned to an armature sized unevenly and turned was sheared
    twice at home."""
    hero = rig("Uneven", location=(9, 3, 0), scale=(1, 2, 0.5), rotation_euler=(0.3, 0, 0.2))
    body = sheet("skinned", size=2.0, location=(9, 3, 0), rotation_euler=(1.57, 0, 0))
    under(body, hero)
    bind(body, hero)


@scene()
def switches():
    """Bugs, fixed 2026-12-24: a property of two switches, or of four or more, ended the import,
    and keyed, the save; three came home as numbers. One of whole numbers stepped at other
    frames at home."""
    kinds = {"on": (True, False), "pair": ([True, False], [False, True]), "three": ([True, False, True], [False, False, True]), "four": ([True, False, True, False], [False] * 4)}
    kinds.update(count=(3, 7), counts=([1, 2, 3], [4, 2, 9]), more=([1, 2, 3, 4], [4, 3, 2, 1]), part=(1.5, 2.5), parts=([1.0, 2.0, 3.0], [2.0, 3.0, 5.0]))
    for keys in (False, True):
        for owner in (sheet(f"told{keys:d}"), rig(f"Told{keys:d}", location=(3 + 3 * keys, 0, 0)).pose.bones["b"]):
            for name, (first, then) in kinds.items():
                owner[name] = first
                if keys:
                    keyed(owner, f'["{name}"]', {1: first, 13: then, 24: first})


@scene()
def laid_still():
    """Bug, fixed 2026-12-24: a channel keyed but still was stated where the surface the object is
    laid on puts it, not where its keys do."""
    ground = sheet("ground", count=6, size=6.0)
    ball = sheet("ball", size=0.2)
    keyed(ball, "location", {1: (-1.5, 0.4, 1.0), 24: (1.5, 0.4, 1.0)})
    held_by(ball, "SHRINKWRAP", target=ground)


# Maya has no such rest: it plays there.
@scene(idle=('Resting.pose.bones["b"].rotation_quaternion',), free=("Resting:a", "Resting:b", "Resting:c", "Resting:side", "worn points"))
def at_rest():
    """Bugs, fixed 2026-12-24: an armature left in Rest Position (as one is after its weights are
    painted) went with no key, and the next save from home had lost its clip for good. And keys
    of a rotation mode its bone is in no more, which play nothing, stayed behind unsaid."""
    hero, body = rig("Resting"), sheet("worn", size=2.0, location=(0, 0, 1), rotation_euler=(1.5, 0, 0))
    hero.pose.bones["b"].rotation_mode = "XYZ"
    keyed(hero.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 0.5, 0)})
    keyed(hero.pose.bones["a"], "location", {1: (0, 0, 0), 24: (0, 0.5, 0)})
    under(body, hero)
    bind(body, hero)
    hero.data.pose_position = "REST"


@scene()
def painted():
    """Bugs, fixed 2026-12-24: weights that do not add up to 1 (a control's *Deform* switched off
    after automatic weights) drew their points toward the origin in Maya, and the lock of a
    vertex group came home as a property of its bone."""
    hero = rig("Painted", location=(2, 1, 0))
    keyed(hero.pose.bones["a"], "location", {1: (0, 0, 0), 24: (0, 0.5, 0)})
    for name, locked in (("shares", ("b",)), ("others", ("b", "c"))):
        body = sheet(name, size=2.0, location=(2, 1, 1), rotation_euler=(1.5, 0, 0))
        under(body, hero)
        bind(body, hero)
        for group in body.vertex_groups:
            group.lock_weight = group.name in locked
    hero.data.bones["side"].use_deform = False


@scene()
def popped_in():
    """Bug, fixed 2026-12-24: a character of no size at the frame the scene stands at (it pops in
    by its size, or its group's) stopped the save: no file was written. Its size at home is the least Blender
    has the inverse of (``MaMatrix.LANDED``): Maya's own, 1e-12, gave its skin points that are no numbers."""
    for name, at in (("own", 0), ("grouped", 3)):
        hero, body = rig(f"hero_{name}", location=(at, 0, 0)), sheet(f"body_{name}", size=2.0, location=(0, 0, 1), rotation_euler=(1.5, 0, 0))
        body.parent = hero
        bind(body, hero)
        sized = hero if name == "own" else link(f"group_{name}")
        keyed(sized, "scale", {1: (0, 0, 0), 5: (1, 1, 1), 24: (1.2, 1.2, 1.2)})
        if sized is not hero:
            hero.parent = sized


@scene()
def own_normals():
    """Bug, fixed 2026-12-24: normals of a person's own (a weighted normal, another mesh's) were
    dropped from every mesh a skin or a shape key moves."""
    hero = rig("Shaded")
    for at, (name, skinned, shaped) in enumerate((("still", 0, 0), ("skinned", 1, 0), ("shaped", 0, 1), ("both", 1, 1))):
        body = sheet(name, size=2.0, location=(3 * at, 0, 1), rotation_euler=(1.5, 0, 0))
        body.data.normals_split_custom_set([Vector((0.3 * math.sin(i), 0.3 * math.cos(i), 1)).normalized() for i in (loop.vertex_index for loop in body.data.loops)])
        if shaped:
            body.shape_key_add(name="Basis")
            key = body.shape_key_add(name="smile")
            for i in (5, 6, 9):
                key.data[i].co.z += 0.4
            keyed(key, "value", {1: 0, 12: 1, 24: 0.2})
        if skinned:
            under(body, hero)
            bind(body, hero)


@scene()
def painted_alike():
    """Bugs, fixed 2026-12-24: of materials whose names begin alike (``Skin``, ``Skin.001``,
    ``Metal.brushed``) or are one (a library's beside the scene's own), one took the faces of all."""
    library = os.path.join(tmp, "library.blend")
    bpy.data.libraries.write(library, {paint("Skin", (0, 0, 1), 0.7)}, fake_user=True)
    bpy.data.materials.remove(bpy.data.materials["Skin"])
    with bpy.data.libraries.load(library, link=True) as (_held, wanted):
        wanted.materials = ["Skin"]
    own = [paint("Skin", (1, 0, 0)), paint("Skin.001", (0, 1, 0)), paint("Metal.brushed", (1, 1, 0)), paint("Metal", (0, 1, 1))]
    for name, worn in (("all", [*own, *wanted.materials]), ("theirs", wanted.materials), ("ours", own[:1]), ("second", own[1:2])):
        body = sheet(name)
        for material in worn:
            body.data.materials.append(material)
        for face in body.data.polygons:
            face.material_index = face.index % len(worn)


@scene(meshes=("text", "tube", "ball"))
def painted_kinds():
    """Bug, fixed 2026-12-24: only a mesh's own slots told their materials, so a text, a tube, a
    metaball and what Geometry Nodes paint arrived gray."""
    text, tube, ball = bpy.data.curves.new("text", "FONT"), bpy.data.curves.new("tube", "CURVE"), bpy.data.metaballs.new("ball")
    text.body, text.extrude, tube.dimensions, tube.bevel_depth = "Lo", 0.05, "3D", 0.1
    line = tube.splines.new("POLY")
    line.points.add(2)
    for at, point in enumerate(line.points):
        point.co = at, at % 2, 0, 1
    ball.elements.new()
    for at, held in enumerate((text, tube, ball)):
        held.materials.append(paint(f"{held.name}_paint", (1, 0.25 * at, 0)))
        link(held.name, held, location=(3 * at, 0, 0))
    group = bpy.data.node_groups.new("paints", "GeometryNodeTree")
    for way in ("INPUT", "OUTPUT"):
        group.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
    into, puts, out = (group.nodes.new(kind) for kind in ("NodeGroupInput", "GeometryNodeSetMaterial", "NodeGroupOutput"))
    puts.inputs["Material"].default_value = paint("by_nodes", (0, 1, 0))
    group.links.new(into.outputs[0], puts.inputs["Geometry"])
    group.links.new(puts.outputs[0], out.inputs[0])
    sheet("noded", location=(0, 4, 0)).modifiers.new("paints", "NODES").node_group = group


@scene()
def sliders():
    """Bug, fixed 2026-12-24: a limit of the place of a bone that rests at a slant to the one
    above it (a face's slider) was left off: Maya's own limits hold a joint along its parent's axes."""
    face = rig("Face")
    bpy.context.view_layer.objects.active = face
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail, parent in (("slider", (0.3, -0.5, 0.8), (0.3, -0.7, 1.0), "a"), ("square", (0, 0, 2), (0, 0, 3), "a"), ("alone", (2, 0, 0), (2, 0.3, 0.8), "")):
        made = face.data.edit_bones.new(name)
        made.head, made.tail = head, tail
        made.parent = face.data.edit_bones.get(parent)
    bpy.ops.object.mode_set(mode="OBJECT")
    keyed(unkeyed(face).pose.bones["a"], "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.4, 0)})
    for name in ("slider", "square", "alone"):
        keyed(face.pose.bones[name], "location", {1: (0, 0, 0), 12: (0.1, 0.5, 0), 24: (0, -0.4, 0.2)})
        sides = {f"use_{end}_{axis}": True for end in ("min", "max") for axis in "xyz"}
        held_by(face.pose.bones[name], "LIMIT_LOCATION", owner_space="LOCAL", use_transform_limit=True, max_y=0.2, **sides)


@scene()
def named_like_channels():
    """Bug, fixed 2026-12-24: a property named as a channel of Maya's moved its object there, or
    was not in the file; keyed, no app could read the file."""
    for at, name in enumerate(("translateX", "tx", "rotate", "v", "tmp")):
        sheet(name, location=(at, 0, 0))[name] = 4.0
    control = sheet("control", location=(0, 3, 0))
    keyed(control, '["scale"]', {1: 0.5, 24: 3.0})
    keyed(control, '["ty"]', {1: 0.0, 24: 1.0})
    limbed = unkeyed(rig("Limbed", location=(4, 3, 0)))
    keyed(limbed.pose.bones["side"], '["radius"]', {1: 0.0, 24: 1.0})
    reads = sheet("reads", location=(3, 3, 0))
    driven(reads, "location", "a + b", 2, a=(control, '["scale"]'), b=(limbed, 'pose.bones["side"]["radius"]'))


@scene()
def bent_by_parenting():
    """Bug, fixed 2026-12-24: a mesh its parenting bends (the parent types *Armature* and
    *Lattice*, which no modifier shows) arrived unbent, and unsaid."""
    hero, body = unkeyed(rig("Hero", location=(1, 0, 0))), sheet("worn", size=2.0, location=(1, 0, 1), rotation_euler=(1.5, 0, 0))
    keyed(hero.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 0.5, 0)})
    under(body, hero)
    bind(body, hero)
    body.modifiers.clear()
    body.parent_type = "ARMATURE"
    cage = link("cage", bpy.data.lattices.new("cage"), scale=(1.5, 1.5, 1.5))
    for at in (0, 5):
        cage.data.points[at].co_deform.x -= 0.5
    keyed(cage, "location", {1: (4, 0, 0), 24: (4.3, 0.2, 0)})
    caged = sheet("caged", parent=cage)
    caged.parent_type = "LATTICE"


@scene()
def hung_askew():
    """Bug, fixed 2026-12-24: what hangs through an inverse its own channels cannot hold (a
    parent sized unevenly, one of the two turned) came home up to 65 degrees off, its keys resampled."""
    from mathutils import Euler, Matrix

    holder = sheet("holder", location=(1, 0, 0), rotation_euler=(0.2, 0.4, 0))
    keyed(holder, "scale", {1: (1, 1, 1), 12: (1.5, 0.8, 1.2), 24: (1, 2, 1)})
    turning = sheet("turning", location=(1, 1, 0), parent=holder)
    turning.matrix_parent_inverse = Matrix.Diagonal((2, 0.5, 1, 1)) @ Euler((0.3, 0, 0.5)).to_matrix().to_4x4()
    keyed(turning, "rotation_euler", {1: (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 4.5, 0.4)})
    wide = sheet("wide", location=(-3, 0, 0), scale=(2, 1, 0.5))
    keyed(wide, "location", {1: (-3, 0, 0), 24: (-2, 1, 0)})
    kept = sheet("kept", location=(-3, 1, 1), rotation_euler=(0.3, 0.8, 1.2))  # hung where it stood
    under(kept, wide)
    below = sheet("below", location=(0, 1, 0), rotation_euler=(0, 0.6, 0), parent=kept)
    keyed(below, "location", {1: (0, 1, 0), 24: (0, 1, 1)})


@scene()
def taking_part():
    """Bug, fixed 2026-12-24: a bone that takes its parent's size *Aligned*, by the *Average* or
    with its *Shear* fixed, or none of its turn, was keyed every frame, its setting lost, and
    came home up to 16 degrees off."""
    for at, how in enumerate(("ALIGNED", "AVERAGE", "FIX_SHEAR", "NONE", "NONE_LEGACY", "FULL")):
        for turns in (True, False) if how in ("ALIGNED", "FULL") else (True,):
            held = unkeyed(rig(f"{how.title()}{'' if turns else 'Still'}", location=(at, 0 if turns else 2, 0)))
            keyed(held.pose.bones["a"], "scale", {1: (1, 1, 1), 12: (1.5, 0.8, 1.2), 24: (1, 2, 1)})
            keyed(held.pose.bones["a"], "rotation_euler", {1: (0, 0, 0), 12: (0.5, 0.3, 0), 24: (0, 0, 0.6)})
            keyed(held.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 0.5, 0.2)})
            keyed(held.pose.bones["side"], "location", {1: (0, 0, 0), 24: (0.1, 0.2, 0.3)})
            held.pose.bones["side"].rotation_euler = 0.2, 0.4, 0.1
            for name in ("b", "c", "side"):
                held.data.bones[name].inherit_scale, held.data.bones[name].use_inherit_rotation = how, turns
            held.data.bones["side"].use_local_location = turns
            body = sheet(f"on {held.name}", size=1.5, location=held.location, rotation_euler=(1.5, 0, 0))
            under(body, held)
            bind(body, held)


@scene()
def sized_from_above():
    """Bug, fixed 2026-12-24: a bone that takes none of its parent's size (*None*) took it after
    all in Maya where a live constraint gives that size: up to 11 % off, and unsaid."""
    for at, (by, own) in enumerate((("COPY_SCALE", False), ("COPY_TRANSFORMS", True), ("COPY_SCALE", True))):
        held = unkeyed(rig(f"Sized{at}", location=(2 * at, 0, 0)))
        lead, hand, palm = (held.pose.bones[name] for name in ("side", "b", "c"))
        for bone in (lead, hand) if own else (lead,):
            keyed(bone, "scale", {1: (1, 1, 1), 12: (0.9, 1.2, 0.8) if bone == lead else (1.1, 0.7, 1.3), 24: (1.3, 0.8, 1.1)})
        con = hand.constraints.new(by)
        con.target, con.subtarget, con.influence = held, "side", 0.7 if at else 1.0
        held.data.bones["c"].inherit_scale = "NONE"
        keyed(palm, "rotation_euler", {1: (0, 0, 0), 12: (0.5, 0.3, 0), 24: (0, 0, 0.6)})


@scene()
def sized_and_still():
    """Bug, fixed 2026-12-26: a bone that takes none of its parent's size (*None*), under a size
    that is set and never plays, came home as one that takes all of it, sized back by its own."""
    for at, own in enumerate((1.0, 1.5)):
        held = unkeyed(rig(f"Still{at}", location=(2 * at, 0, 0)))
        held.pose.bones["a"].scale, held.pose.bones["b"].scale = (2, 2, 2), (own, own, own)
        held.data.bones["c"].inherit_scale = "NONE"
        keyed(held.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0, 0.5, 0.2), 24: (0.4, 0, 0)})
        keyed(held.pose.bones["c"], "rotation_euler", {1: (0, 0, 0), 12: (0.5, 0.3, 0), 24: (0, 0, 0.6)})


@scene(sampled=[f'Eased.pose.bones["b"].bbone_{word}[0]' for word in ("curveoutx", "easein")])
def bent_by_no_node():
    """Bug, fixed 2026-12-25: what drives how a bone bends some way no node of Maya's works out
    was said to be keyed there, and was not: up to 81 cm off."""
    held = unkeyed(rig("Eased"))
    held.data.bones["b"].bbone_segments = 5
    for path in ("bbone_easein", "bbone_curveoutx"):
        held.pose.bones["b"].driver_add(path).driver.expression = "erf(frame / 12)"
    bind(sheet("body", count=9, size=3.0, location=(0.5, 0, 1), rotation_euler=(1.5, 0, 0)), held)


@scene()
def bent_along():
    """Bug, fixed 2026-12-24: a mesh on a bone that bends along its length (a *Bendy Bone*)
    followed it in Maya as one stiff bone, up to 1 m off, and unsaid."""
    held = unkeyed(rig("Bendy", location=(1, 0, 0)))
    bones, pose = held.data.bones, held.pose.bones
    for name, count in (("a", 4), ("b", 6), ("c", 3), ("side", 2)):
        bones[name].bbone_segments = count
    keyed(pose["a"], "rotation_euler", {1: (0, 0, 0), 12: (0.5, 0.3, 0), 24: (0, 0.9, 0.6)})
    keyed(pose["b"], "rotation_euler", {1: (0, 0, 0), 12: (-1.1, 0, 0.4), 24: (0.6, 0.5, 0.2)})
    keyed(pose["b"], "scale", {1: (1, 1, 1), 24: (1.2, 1.2, 1.2)})
    keyed(pose["c"], "location", {1: (0, 0, 0), 24: (0, 0, 0)})
    keyed(pose["side"], "location", {1: (0, 0, 0), 24: (0.1, 0.2, 0.3)})
    keyed(pose["side"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0.2, 1.3)})
    for word, value in {"curveinx": 0.2, "curveoutz": -0.1, "rollout": 0.7, "easein": 0.6, "scaleout": (1.3, 1.2, 0.7)}.items():
        setattr(pose["c"], f"bbone_{word}", value)
    bones["b"].bbone_curveinz, bones["b"].bbone_rollin, bones["b"].bbone_easeout = 0.05, 0.3, 0.8
    keyed(pose["b"], "bbone_curveoutx", {1: 0, 12: 0.4, 24: -0.2})
    keyed(pose["c"], "bbone_scaleout", {1: (1.3, 1.2, 0.7), 24: (0.6, 0.9, 1.5)})
    held["swell"] = 0.0
    keyed(held, '["swell"]', {1: 0.0, 24: 0.8})
    for word, reads, at in (("bbone_easein", "1 + swell", -1), ("bbone_scalein", "1 + swell / 2", 0)):
        driven(pose["a"], word, reads, at, swell=(held, '["swell"]'))
    driven(link("follower", location=(4, 0, 0)), "location", "bend * 2", 2, bend=(held, 'pose.bones["b"].bbone_curveoutx'))
    bones["side"].bbone_handle_type_start, bones["side"].bbone_custom_handle_start = "TANGENT", bones["b"]
    bones["side"].bbone_handle_type_end, bones["side"].bbone_custom_handle_end = "RELATIVE", bones["c"]
    body = sheet("skinned", count=9, size=3.0, location=(1.5, 0, 1), rotation_euler=(1.5, 0, 0))
    bind(body, held)


@scene()
def bent_in_a_track():
    """A Bendy Bone's bend that a clip in an NLA track alone keys, over the clip that turns another bone."""
    held = unkeyed(rig("Tracked"))
    held.data.bones["b"].bbone_segments = 5
    for owner, path, keys in ((held.pose.bones["a"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0.3)}), (held.pose.bones["b"], "bbone_curveoutx", {1: 0, 12: 0.4, 24: -0.2})):
        keyed(owner, path, keys)
        motion = held.animation_data
        action, slot, motion.action = motion.action, motion.action_slot, None
        strip = motion.nla_tracks.new().strips.new(path, 1, action)
        strip.action_slot, strip.blend_type = slot, "ADD"
    bind(sheet("tracked", count=9, size=3.0, location=(0.5, 0, 1), rotation_euler=(1.5, 0, 0)), held)


@scene(free=("Legs0:shin", "Legs1:shin"))
def turned_by_its_goal():
    """Bug, fixed 2026-12-24: an IK whose goal turns the end of its chain too (*Rotation*) left
    that end to Maya's own solver: up to 79 cm and 166 degrees off, said only as a chain no pole holds."""
    chain = (("hip", (0, 0, 2), (0, -0.45, 1.1), None), ("shin", (0, -0.45, 1.1), (0, 0.1, 0.3), "hip"), ("foot", (0, 0.1, 0.3), (0, -0.3, 0.1), "shin"), ("toe", (0, -0.3, 0.1), (0, -0.5, 0.1), "foot"), ("ctl", (0, -0.3, 0.1), (0, -0.7, -0.1), None))
    for at, bent in enumerate((False, True)):
        legs = link(f"Legs{at}", bpy.data.armatures.new(f"Legs{at}"), location=(2 * at, 0, 0))
        bpy.context.view_layer.objects.active = legs
        bpy.ops.object.mode_set(mode="EDIT")
        for name, head, tail, parent in chain:
            bone = legs.data.edit_bones.new(name)
            bone.head, bone.tail, bone.parent = head, tail, legs.data.edit_bones.get(parent or "")
        bpy.ops.object.mode_set(mode="OBJECT")
        goal, toe = legs.pose.bones["ctl"], legs.pose.bones["toe"]
        toe.rotation_mode = "XYZ"
        keyed(toe, "rotation_euler", {1: (0, 0, 0), 24: (0.5, 0, 0.2)})
        goal.rotation_mode = "XYZ"
        keyed(goal, "location", {1: (0, 0, 0), 12: (0.1, -0.2, 0.15), 24: (-0.1, -0.2, 0.2)})
        keyed(goal, "rotation_euler", {1: (0, 0, 0), 12: (0.3, 0.2, 0), 24: (-0.3, 0, 0.3)})
        held_by(legs.pose.bones["foot"], "IK", target=legs, subtarget="ctl", chain_count=3, use_rotation=True)
        if bent:  # its bones keyed beneath the solve, and the one at its end moved off there
            keyed(toe, "location", {1: (0, 0.1, 0), 24: (0.1, 0.3, 0.1)})
            keyed(legs.pose.bones["shin"], "rotation_quaternion", {1: (1, 0, 0, 0), 24: (0.98, 0.199, 0, 0)})
            keyed(legs.pose.bones["foot"], "rotation_quaternion", {1: (1, 0, 0, 0), 24: (0.98, 0, 0.199, 0)})


@scene(free=("Long:lo",))
def stretched_by_its_goal():
    """Bug, fixed 2026-12-24: the bones an IK stretches (*IK Stretch*) came home with a size keyed
    every frame, which it then stretched again: 16 to 22 cm off."""
    leg = link("Long", bpy.data.armatures.new("Long"))
    bpy.context.view_layer.objects.active = leg
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail, parent in (("up", (0, 0, 2), (0, -0.2, 1), None), ("lo", (0, -0.2, 1), (0, 0, 0), "up")):
        bone = leg.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = head, tail, leg.data.edit_bones.get(parent or "")
    bpy.ops.object.mode_set(mode="OBJECT")
    leg.pose.bones["up"].ik_stretch = leg.pose.bones["lo"].ik_stretch = 0.3
    goal = link("goal")
    keyed(goal, "location", {1: (0, 0, 0), 12: (0.3, -0.4, 0.6), 24: (-0.2, 0.3, -0.5)})
    held_by(leg.pose.bones["lo"], "IK", target=goal, chain_count=2)


@scene()
def limited_in_turn():
    """Bug, fixed 2026-12-24: a limit of a place before the constraints that move it on came home
    after them, its owner up to 1.8 m off."""
    led = link("led", location=(1, 0, 0))
    keyed(led, "location", {1: (1, 0, 0), 24: (0, 2, 1)})
    held = sheet("held", location=(0, 5, 0))
    keyed(held, "location", {1: (0, 5, 0), 24: (1, 5, 0)})
    held_by(held, "LIMIT_LOCATION", use_max_x=True, max_x=0.3)
    held_by(held, "COPY_LOCATION", target=led, use_offset=True)
    held_by(held, "LIMIT_LOCATION", use_min_z=True, min_z=0.4)
    held_by(held, "LIMIT_LOCATION", use_max_y=True, max_y=0.0, mute=True)


@scene()
def driven_at_a_slant():
    """Bug, fixed 2026-12-24: a driver that reads the location of a bone at a slant to the one it
    hangs under, which no one channel of its joint holds, was keyed every frame, there and home;
    and beside one that sizes the bone it hangs under, all came home the bones of one armature."""
    lids = unkeyed(rig("Lids"))
    keyed(lids.pose.bones["side"], "location", {1: (0, 0, 0), 12: (0.2, 0.3, 0.1), 24: (-0.3, 0.1, 0.4)})
    keyed(lids.pose.bones["b"], "location", {1: (0, 0, 0), 24: (0.1, 0.1, 0)})
    place = 'pose.bones["side"].location[%d]'
    driven(link("one", location=(2, 0, 0)), "location", "way * 2 + 0.1", 2, way=(lids, place % 1))
    driven(link("squared", location=(3, 0, 0)), "location", "way ** 2 - side", 2, way=(lids, place % 1), side=(lids, place % 0))
    driven(lids.pose.bones["a"], "scale", "1 + way / 4", 1, way=(lids, place % 2))


@scene()
def flagged():
    """Bug, fixed 2026-12-24: a driver with an operator of whole numbers' bits (``~``, ``&``, a
    shift) was keyed every frame, though each is plain arithmetic of its numbers."""
    flags = link("flags")
    flags["bits"] = 0
    keyed(flags, '["bits"]', {1: 1, 8: 6, 16: 5, 24: 3})
    for point in AnimUtils.get_fcurves([flags])[0].keyframe_points:
        point.interpolation = "CONSTANT"
    reads = {"bits": (flags, '["bits"]')}
    driven(link("first", location=(2, 0, 0)), "location", "bits & 1", 2, **reads)
    driven(link("second", location=(3, 0, 0)), "location", "((bits >> 1) & 1) * 0.5", 2, **reads)
    driven(link("rest", location=(4, 0, 0)), "location", "(~bits + 8) / 10", 2, **reads)


@scene()
def fringed():
    """Bug, fixed 2026-12-24: a mesh with edges beside its faces held their points in its Maya
    file, and any point alone, which Maya then opens with "invalid or unused components ... data loss"."""
    held = bpy.data.meshes.new("fringe")
    held.from_pydata([(5, 5, 5), (0, 0, 0), (1, 0, 0), (2, 2, 2), (1, 1, 0), (9, 9, 9), (0, 1, 0), (3, 2, 2), (4, 4, 4)], [(0, 3), (3, 7), (7, 4), (7, 8)], [(1, 2, 4, 6)])  # one point of no edge
    held.uv_layers.new(name="map")
    link("fringe", held)


@scene()
def far_off():
    """Bug, fixed 2026-12-24: far from where its armature stands, a bone joined to the one above
    it was loose after a second trip, and marked as meant so for good."""
    far = rig("Far", location=(3.3, -2.7, 1.9), rotation_euler=(0.4, 0.7, -1.1))
    unkeyed(far)
    bpy.context.view_layer.objects.active = far
    bpy.ops.object.mode_set(mode="EDIT")
    some = random.Random(7)
    way = lambda size: Vector([some.uniform(-size, size) for _axis in range(3)])  # noqa: E731
    for chain in range(60):
        above, at = None, way(9.0)
        for link in range(6):
            made = far.data.edit_bones.new(f"far{chain}_{link}")
            made.head, made.tail, made.parent = at, at + way(2.0), above
            made.use_connect, made.roll = above is not None and link != 5, some.uniform(-3, 3)  # the last only stands there
            above, at = made, made.tail.copy()
    bpy.ops.object.mode_set(mode="OBJECT")
    for bone in far.pose.bones:
        bone.rotation_mode = "XYZ"


@scene()
def turned_at_rest():
    """Bug, fixed 2026-12-24: an object or a bone turned by a quaternion, or by an axis and an
    angle, with no key on it, came home turned by angles, and a bone at rest in an order of its
    own by a quaternion."""
    held = unkeyed(rig("Rest"))
    for at, (mode, bone) in enumerate(zip(("QUATERNION", "AXIS_ANGLE", "XYZ", "YZX"), held.pose.bones)):
        for owner in (sheet(f"rest{at}", location=(3 + 2 * at, 0, 0)), bone):
            owner.rotation_mode = mode
            owner.rotation_quaternion, owner.rotation_axis_angle = (0.8, 0, 0.6, 0), (0.7, 0.6, 0, 0.8)
            if at % 2:
                owner.rotation_euler = (0.2, 0.3, -0.4)


@scene()
def turned_by_four_keys():
    """Bug, fixed 2026-12-24: a turn keyed by a quaternion or by an axis and an angle, Blender's
    own way of keying a bone, came home keyed by angles, at two to three times the keys, and
    stood half a degree off between them."""
    from mathutils import Quaternion

    def turns(owner, kind):
        owner.rotation_mode = "QUATERNION"
        keyed(owner, "rotation_quaternion", {1: Quaternion(), 7: Quaternion((0.6, 0, 0.8), 0.6), 13: Quaternion((0, 0, 1), -0.6), 24: Quaternion((0, 1, 0), -0.8)})
        for curve in AnimUtils.get_fcurves([owner.id_data]):
            if owner == owner.id_data or f'"{owner.name}"' in curve.data_path:
                for key in curve.keyframe_points:
                    key.interpolation = kind

    for at, kind in enumerate(("BEZIER", "LINEAR", "CONSTANT")):
        turns(sheet(kind, location=(2 * at, 3, 0)), kind)
        held = unkeyed(rig(f"Turned{at}", location=(2 * at, 0, 0)))
        turns(held.pose.bones["a"], kind)
        turns(held.pose.bones["c"], kind)
        spun = held.pose.bones["side"]
        spun.rotation_mode = "AXIS_ANGLE"
        keyed(spun, "rotation_axis_angle", {1: (0.2, 0.6, 0, 0.8), 12: (1.5, 0, 0.6, 0.8), 24: (1.0, 0.8, 0.6, 0)})


@scene()
def loose():
    """A skin whose mesh hangs on nothing, its armature's object moved: by keys, by a constraint, not
    at all while the mesh is moved, and by a clip in a track and nothing else. An armature object's own motion moves no point of such a mesh,
    and Maya's joints carry it into every one they hold, so the points stood where nothing is, and what
    came home had the armature's object made one of its bones."""
    for at, name in enumerate(("Keyed", "Held", "Still", "Clip")):
        armature = rig(name, location=(4 * at, 1, 0), rotation_euler=(0.2, 0.1, 0.5), scale=(0.5, 0.5, 0.5) if at else (1, 1, 1))
        body = sheet(f"{name}_Body", 6, 1.6, location=(4 * at, 1.1, 0.4), rotation_euler=(0.3, 0.2, 0.1))
        bind(body, armature)
        moved = {0: armature, 1: link("cart", None, location=(4, 0, 0)), 2: body, 3: armature}[at]
        here = tuple(moved.location)
        keyed(moved, "location", {1: here, 24: (here[0] + 1, here[1] + 3, here[2] + 0.5)})
        keyed(moved, "rotation_euler", {1: tuple(moved.rotation_euler), 24: (0.6, -0.4, 1.1)})
        if at == 1:
            held_by(armature, "COPY_TRANSFORMS", target=moved, mix_mode="AFTER")
        if at == 3:
            motion = armature.animation_data
            action, slot = motion.action, motion.action_slot
            motion.action = None
            motion.nla_tracks.new().strips.new("Clip", 1, action).action_slot = slot


@scene()
def a_leap():
    """A leap, a crouch before it: the bone rests on end, so its way forward lies along another axis of
    its joint. From the crouch on its way up eases as its way forward does, and the way forward took
    the curve of the way up, crouch and all: it stood ahead of its start, and nothing said so."""
    armature = unkeyed(rig("Leaper"))
    bpy.ops.object.mode_set(mode="EDIT")
    armature.data.edit_bones["a"].roll = 0
    bpy.ops.object.mode_set(mode="OBJECT")
    keyed(armature.pose.bones["a"], "location", {1: (0, 0, 0), 12: (0, -0.3, 0), 24: (0, 1, -1.5)})
    keyed(armature.pose.bones["side"], "location", {1: (0, 0.2, 0.1), 12: (0.1, 0, 0), 24: (0.3, 0.4, 0.2)})


@scene()
def carried():
    """Bug, fixed 2026-12-24: an armature that a constraint carries came home with its bones
    resting as far off as that had carried it, once more with each trip."""
    saddle = link("saddle", location=(1, 2, 3), rotation_euler=(0.2, 0.3, 0.4))
    keyed(saddle, "location", {1: (1, 2, 3), 24: (4, 1, 3)})
    keyed(saddle, "rotation_euler", {1: (0.2, 0.3, 0.4), 24: (0.5, 0, 1)})
    rider, body = unkeyed(rig("Rider")), sheet("Body", 6, 2.0)
    held_by(rider, "CHILD_OF", target=saddle)
    keyed(rider.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0.3)})
    body.parent = rider
    bind(body, rider)


@scene()
def rig_on_a_bone():
    """Bug, fixed 2026-12-24: a prop with an armature of its own on a character's bone, or on an empty
    there. Its joints carried the bone's motion to its mesh, and the mesh took it once more: 1.5 m off
    in Maya and at home. And only the character's armature came home, the prop's bones among its own."""
    hero, body = rig("Hero"), sheet("Hero_Body", 6, 2.0)
    body.parent = hero
    bind(body, hero)
    socket = link("socket", location=(1.2, 0.1, 1))
    for name, at, over in (("Bow", (0.3, 0.2, 1.4), None), ("Quiver", (1.3, 0.1, 1.2), socket)):
        prop, cover = rig(name, location=at, scale=(0.4, 0.4, 0.4)), sheet(f"{name}_Body", 6, 0.8, location=at)
        under(cover, prop)
        bind(cover, prop)
        if over is not None:
            under(prop, over)
        else:
            on_bone(prop, hero, "b")
    on_bone(socket, hero, "side")


@scene()
def worn_by_a_skin():
    """Bug, fixed 2026-12-24: what hangs under a skinned mesh, as its eyes and an empty that something
    follows, and an empty beside it in the group of a rig's geometry: the rig walked, and they stood
    still in Maya and at home, 1.6 m off."""
    for at, name in enumerate(("Bare", "Grouped")):
        root = link(name, location=(3 * at, 0, 0))
        hero, body = rig(f"{name}_Rig", location=(3 * at, 0, 0)), sheet(f"{name}_Body", 6, 2.0, location=(3 * at, 0, 0.5))
        under(hero, root)
        bind(body, hero)
        look = link(f"{name}_Look", location=(3 * at + 0.2, -0.5, 1.9))
        if at:
            group = link("Geometry", location=(3, 0, 0))
            under(group, root)
            under(body, group), under(look, group)
        else:
            under(body, hero), under(look, body)
            under(sheet("Eyes", 2, 0.3, location=(0.4, 0.2, 1.8)), body)
        held_by(sheet(f"{name}_Watcher", 2, 0.4, location=(3 * at, 4, 0)), "COPY_LOCATION", target=look)
        keyed(root, "location", {1: (3 * at, 0, 0), 24: (3 * at + 1, 1.2, 0.3)})


@scene()
def feet_of_their_own():
    """Bug, fixed 2026-12-24: a foot on an IK leg, turned or moved there by keys or a constraint of
    its own. Maya solved a foot's constraint as part of the leg, and played the leg up to 144
    degrees off in parallel; a foot moved off the shin's end took the leg with it, and both were baked."""
    limb = (("hips", (0, 0, 1), (0, 0, 1.2), None), ("thigh", (0, 0, 1), (0, -0.05, 0.5), "hips"), ("shin", (0, -0.05, 0.5), (0, 0, 0.1), "thigh"), ("foot", (0, 0, 0.1), (0, -0.15, 0), "shin"), ("goal", (0, 0, 0.1), (0, 0.2, 0.1), None), ("knee", (0, -0.6, 0.5), (0, -0.7, 0.5), None))
    for at, name in enumerate(("Turned", "Moved", "Placed")):
        leg = link(name, bpy.data.armatures.new(name), location=(at, 0, 0))
        bpy.context.view_layer.objects.active = leg
        bpy.ops.object.mode_set(mode="EDIT")
        for bone, head, tail, parent in limb:
            made = leg.data.edit_bones.new(bone)
            made.head, made.tail, made.parent = head, tail, leg.data.edit_bones.get(parent or "")
            made.use_connect = bone == "shin" or bone == "foot" and not at
        bpy.ops.object.mode_set(mode="OBJECT")
        bones = leg.pose.bones
        held_by(bones["shin"], "IK", target=leg, subtarget="goal", pole_target=leg, pole_subtarget="knee", pole_angle=math.radians(-90), chain_count=2)
        keyed(bones["goal"], "location", {1: (0, 0, 0), 12: (0, 0.2, 0.3), 24: (0, 0.1, 0)})
        for bone in bones:
            bone.rotation_mode = "XYZ"
        keyed(bones["goal"], "rotation_euler", {1: (0, 0, 0), 12: (0.6, 0.2, 0.1), 24: (-0.2, 0, 0.3)})
        if name == "Moved":
            keyed(bones["foot"], "location", {1: (0, 0, 0), 12: (0, 0.1, 0.05), 24: (0.05, 0, 0.1)})
        if name == "Placed":
            held_by(bones["foot"], "COPY_LOCATION", target=leg, subtarget="knee", influence=0.3)
        else:
            held_by(bones["foot"], "COPY_ROTATION", target=leg, subtarget="goal", owner_space="LOCAL", target_space="LOCAL")
        body = sheet(f"{name}_Skin", 4, location=(at, 0, 0.5))
        bind(body, leg)


@scene()
def short_bones():
    """Bug, fixed 2026-12-25: every bone shorter than a centimeter (an eyelid, a fingertip) came
    home a centimeter long, and a leg of such bones on IK was turned and given helpers."""
    limb = (("hip", (0, 0, 0.01), (0, 0, 0.015), None), ("femur", (0, 0, 0.01), (0.006, -0.001, 0.012), "hip"), ("tibia", (0.006, -0.001, 0.012), (0.012, 0, 0.001), "femur"), ("claw", (0.012, 0, 0.001), (0.014, 0, 0), "tibia"), ("goal", (0.012, 0, 0.001), (0.012, 0.004, 0.001), None), ("knee", (0.006, -0.02, 0.012), (0.006, -0.024, 0.012), None))
    bug = link("Bug", bpy.data.armatures.new("Bug"))
    bpy.context.view_layer.objects.active = bug
    bpy.ops.object.mode_set(mode="EDIT")
    for bone, head, tail, parent in limb:
        made = bug.data.edit_bones.new(bone)
        made.head, made.tail, made.parent = head, tail, bug.data.edit_bones.get(parent or "")
    bpy.ops.object.mode_set(mode="OBJECT")
    held_by(bug.pose.bones["tibia"], "IK", target=bug, subtarget="goal", pole_target=bug, pole_subtarget="knee", chain_count=2)
    keyed(bug.pose.bones["goal"], "location", {1: (0, 0, 0), 12: (0, 0.002, 0.002), 24: (0.001, 0, 0)})


@scene()
def hooked_on_controls():
    """Bug, fixed 2026-12-25: a control drawn by a curve that a hook hangs on came home an
    Empty, its curve gone."""

    def drawn(name, points, at=0.0):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        line = data.splines.new("POLY")
        line.points.add(len(points) - 1)
        for point, place in zip(line.points, points):
            point.co = (*place, 1)
        return link(name, data, location=(0, 0, at))

    cable = drawn("Cable", ((0, 0, 0), (0, 0, 1), (0, 0, 2)))
    for at in range(3):
        grip = drawn(f"grip_{at}", ((-0.2, -0.2, 0), (0.2, -0.2, 0), (0.2, 0.2, 0), (-0.2, 0.2, 0)), at)
        bpy.context.view_layer.update()
        hook = cable.modifiers.new(f"Hook_{at}", "HOOK")
        hook.object, hook.matrix_inverse = grip, grip.matrix_world.inverted()
        hook.vertex_indices_set([at])
    keyed(bpy.data.objects["grip_1"], "location", {1: (0, 0, 1), 24: (0.5, 0, 1)})


@scene()
def read_by_drivers():
    """Bug, fixed 2026-12-24: every bone a driver reads came home turned a quarter, so what was
    keyed on it by hand turned about another axis."""
    arm = unkeyed(rig("Arm"))
    bones = boned(arm, fan=((0, 0, 1), (0.1, 0.4, 1.3), "a"), curl=((0.6, 0, 1), (0.6, 0, 1.4), "a"), jaw=((0.2, 0, 1.8), (0.4, -0.5, 1.9), "b"))
    for name in ("fan", "curl", "jaw"):
        bones[name].rotation_mode = "XYZ"
    keyed(bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0.3, 0.6, 0.9), 24: (0.4, -0.2, 0.1)})
    keyed(bones["curl"], "rotation_euler", {1: (0, 0, 0), 12: (0.9, 0.4, -0.3), 24: (0, 0.2, 0.5)})
    keyed(bones["curl"], "location", {1: (0, 0, 0), 24: (0.1, 0.3, -0.1)})
    keyed(bones["curl"], "scale", {1: (1, 1, 1), 24: (1, 1.5, 1)})
    curl = 'pose.bones["curl"].'
    driven(arm, 'pose.bones["c"].rotation_euler', "x - y / 2", 0, x=(arm, f"{curl}rotation_euler[0]"), y=(arm, f"{curl}rotation_euler[1]"))
    driven(arm, 'pose.bones["fan"].rotation_euler', "z / 2 + x / 4", 2, z=(arm, "b", "ROT_Z"), x=(arm, "b", "ROT_X"))
    driven(arm, 'pose.bones["jaw"].rotation_euler', "y + s - 1", 0, y=(arm, f"{curl}location[1]"), s=(arm, f"{curl}scale[1]"))


@scene()
def pistons():
    """Bug, fixed 2026-12-24: two bones that track each other, a piston's halves, read each other
    whole in Maya, a loop it plays a frame late (by 62 cm) and nothing said."""
    engine = unkeyed(rig("Engine"))
    keyed(engine.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0, 0, 0.7), 24: (0.2, 0, -0.3)})
    pairs = {"cylinder": (-0.5, "DAMPED_TRACK", {}), "tube": (0.5, "STRETCH_TO", {"rest_length": 0.5}), "strut": (1.0, "LOCKED_TRACK", {"track_axis": "TRACK_Y", "lock_axis": "LOCK_X"})}
    bones = {}
    for name, (y, _kind, _set) in pairs.items():
        bones[name], bones[f"{name}_rod"] = ((0.1, y, 0.3), (0.3, y, 0.6), "a"), ((0.7, y, 1.5), (0.5, y, 1.2), "b")
    bones = boned(engine, **bones)
    for name, (_y, kind, settings) in pairs.items():
        for owner, target in ((name, f"{name}_rod"), (f"{name}_rod", name)):
            held_by(bones[owner], kind, target=engine, subtarget=target, **settings)
    keyed(bones["tube_rod"].constraints[0], "influence", {1: 1.0, 12: 0.5, 24: 1.0})
    for bone in bones:
        bone.rotation_mode = "XYZ"
    keyed(bones["cylinder_rod"], "location", {1: (0, 0, 0), 24: (0.2, 0.1, -0.1)})


@scene(frames=QUARTERS)
def driven_shapes():
    """Bug, fixed 2026-12-24: a shape key a driver plays arrived with a key at every frame, unsaid,
    and came home with no driver: a mesh bound or not, by a bone's turn, its size or a property."""
    hero = unkeyed(rig("Hero"))
    keyed(hero.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (1, 0.2, 0), 24: (-0.4, 0, 0.5)})
    keyed(hero.pose.bones["b"], "scale", {1: (1, 1, 1), 24: (1.5, 1, 1)})
    amount = control(amount={1: 0.0, 12: 1.0, 24: 0.25}, on={1: 0.0, 24: 3.0}), '["amount"]'
    turn = hero, "b", "ROT_X"
    for at, (name, expression, reads) in enumerate((
        ("full", "max(0, x)", dict(x=turn)),
        ("plain", "x", dict(x=turn)),
        ("loose", "max(0, x)", dict(x=turn)),
        ("sized", "x - 1", dict(x=(hero, "b", "SCALE_X"))),
        ("told", "a", dict(a=(hero, 'pose.bones["b"].rotation_euler[0]'))),
        ("chosen", "smoothstep(0, 1, a) if k > 1 else a * 0.5", dict(a=amount, k=(amount[0], '["on"]'))),
        ("timed", "0.5 + 0.5 * sin(frame / 5)", {}),
    )):
        body = sheet(name, size=2.0, location=(3 * at, 0, 1), rotation_euler=(1.5, 0, 0))
        (smile, _still) = shaped(body, "Smile", "Still")
        driven(smile, "value", expression, **reads)
        if at < 2:
            under(body, hero)
            bind(body, hero)


@scene(frames=QUARTERS)
def shapes_read():
    """Bug, fixed 2026-12-24: what a driver reads off a shape key (another key, another mesh's, an
    object) was left behind; and one relative to another key, one muted, one a group holds back.
    Which key one is relative to was lost, unsaid."""
    amount = control(amount={1: 0.0, 12: 1.0, 24: 0.25}), '["amount"]'
    face = sheet("face")
    smile, frown, both, off, part = shaped(face, "Smile", "Frown", "Both", "Off", "Part")
    keys = face.data.shape_keys
    keyed(smile, "value", {1: 0.0, 12: 1.0, 24: 0.25})
    for key, expression, reads in ((frown, "a", dict(a=amount)), (both, "a * b", dict(a=(keys, 'key_blocks["Smile"].value'), b=(keys, 'key_blocks["Frown"].value'))), (off, "a", dict(a=amount)), (part, "1 - a", dict(a=amount))):
        driven(key, "value", expression, **reads)
    frown.relative_key, part.relative_key, off.mute, part.vertex_group = smile, frown, True, "half"
    face.vertex_groups.new(name="half").add(range(4, 12), 0.5, "REPLACE")
    (echo,) = shaped(sheet("echo", location=(2, 0, 0)), "Echo")
    driven(echo, "value", "a", a=(keys, 'key_blocks["Frown"].value'))
    driven(sheet("reader", location=(4, 0, 0)), "location", "a", 2, a=(keys, 'key_blocks["Smile"].value'))


@scene(frames=QUARTERS)
def shapes_held():
    """Bugs, fixed 2026-12-24: past the ends of a shape key's slider, where Blender holds its value,
    Maya's weight went on: driven, through a curve, or by keys of its own. The ends a person gave
    one, and its lock, were lost, unsaid."""
    amount = control(amount={1: -1.0, 12: 2.0, 24: 0.3}), '["amount"]'
    plain, wide, through, bent, inside, own, rest = shaped(sheet("held", count=4), "Plain", "Wide", "Through", "Bent", "Inside", "Own", "Rest")
    wide.slider_min, wide.slider_max = -0.5, 1.5
    rest.slider_max, rest.slider_min, rest.lock_shape = 3.0, 2.0, True
    curves = [driven(key, "value", "a * 2" if key == wide else "a", a=amount) for key in (plain, wide, through, bent, inside)]
    curved(curves[2], (0, 0), (0.6, 1), straight=True)
    curved(curves[3], (-1, -0.4), (0.5, 1.4), (2, 0.5))
    curved(curves[4], (0, 0.1), (1, 0.9))
    keyed(own, "value", {1: 0.0, 12: 1.0, 24: 0.0})
    curve = AnimUtils.get_fcurves(own.id_data)[0]
    for key in curve.keyframe_points:
        key.co.y *= 1.6
    curve.update()


@scene(frames=QUARTERS)
def shapes_between():
    """Bug, fixed 2026-12-24: an in-between, a key that a driver plays by another's value, was baked;
    worn by two meshes, one of them bound, Maya has a blend shape for each and one alone was driven."""
    amount = control(amount={1: 0.0, 12: 1.0, 24: 0.25}), '["amount"]'
    face = sheet("face")
    smile, half = shaped(face, "Smile", "Smile_half")
    half.slider_min, half.slider_max = -10, 10  # an in-between's own holds nothing its target's does not
    driven(smile, "value", "a", a=amount)
    curved(driven(half, "value", "w", w=(face.data.shape_keys, 'key_blocks["Smile"].value')), (0, 0), (0.3, 1), (1, 0), straight=True)
    one = sheet("one", location=(0, 3, 0))
    driven(shaped(one, "Smile")[0], "value", "a", a=amount)
    link("two", one.data, location=(3, 3, 0))
    hero = unkeyed(rig("Hero", location=(6, 3, 0)))
    keyed(hero.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 12: (0.7, 0, 0), 24: (0, 0.5, 0)})
    bind(link("three", one.data, location=(6, 3, 0)), hero)


def way(name, points, kind="BEZIER", closed=False, radii=(), tilts=(), **settings):
    """A curve through *points* that a Follow Path runs down, as Blender makes one."""
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions, data.use_path = "3D", True
    line = data.splines.new(kind)
    held = line.bezier_points if kind == "BEZIER" else line.points
    held.add(len(points) - 1)
    for point, at in zip(held, points):
        point.co = at if kind == "BEZIER" else (*at, 1.0)
        if kind == "BEZIER":
            point.handle_left_type = point.handle_right_type = "AUTO"
    for name_, values in (("radius", radii), ("tilt", tilts)):
        for point, value in zip(held, values):
            setattr(point, name_, value)
    if kind == "NURBS":
        line.order_u, line.use_endpoint_u = 4, not closed
    line.use_cyclic_u = closed
    for setting in [setting for setting in settings if hasattr(data, setting) and setting != "location"]:
        setattr(data, setting, settings.pop(setting))
    return link(name, data, **settings)


def runs(owner, curve, shares, **settings):
    """*owner* on a Follow Path down *curve*, keyed to stand at *shares* of it, ``{frame: share}``."""
    con = held_by(owner, "FOLLOW_PATH", target=curve, **{"use_fixed_location": True, "use_curve_follow": True, "forward_axis": "FORWARD_Y", **settings})
    if shares:
        keyed(con, "offset_factor", shares)
    return con


LOOP, HILL = ((0, 0, 0), (2, 1, 0.5), (4, 0, 0), (3, -2, 0.2)), ((0, 0, 0), (1, 0.5, 0.3), (2, -0.5, 0.8), (3, 0, 0))


@scene(near=CHORDS)
def round_a_loop():
    """Bugs, fixed 2026-12-24: what runs down a closed curve was keyed: Blender starts a closed
    Bezier at its last point, Maya a curve at its first, and Maya's path stands at the end of
    the way where Blender's goes round again."""
    loop = way("loop", LOOP, closed=True, tilts=(0, 0.3, 0, 0))
    runs(sheet("once"), loop, {1: 0.1, 24: 0.9})
    runs(sheet("laps", location=(0.3, 0.2, 0.1)), loop, {1: -0.4, 24: 2.7})
    runs(sheet("level"), loop, {1: 0.0, 24: 3.0}, use_curve_follow=False)
    runs(sheet("nurbs"), way("nurbs_way", LOOP, "NURBS", True, location=(0, 5, 0)), {1: 0.2, 24: 1.7})
    runs(sheet("straight"), way("straight_way", LOOP, "POLY", True, location=(0, 10, 0)), {1: 0.2, 24: 1.7}, use_curve_follow=False)
    control = sheet("control", location=(0, -5, 0))
    keyed(control, '["go"]', {1: 0.0, 24: 1.6})
    driven(runs(sheet("driven"), loop, {}), "offset_factor", "go", go=(control, '["go"]'))
    timed = way("timed", LOOP, closed=True, location=(6, 0, 0), path_duration=10)
    keyed(timed.data, "eval_time", {1: 0.0, 24: 23.0})
    runs(sheet("clocked"), timed, {}, use_fixed_location=False, offset=-3)


@scene(near=CHORDS)
def on_and_on():
    """Bug, fixed 2026-12-24: straight keys that go straight on (*Linear Extrapolation*, *Animate
    Path*) stood still past their last in Maya, which goes on by that key's own tangent, so what
    ran down a curve by them was keyed."""
    def goes_on(owner):
        for curve in AnimUtils.get_fcurves([owner]):
            curve.extrapolation = "LINEAR"
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"

    wheel = sheet("wheel", location=(0, 5, 0))
    keyed(wheel, "rotation_euler", {5: (0, 0, 0), 9: (0.4, 0, 1.0)})
    goes_on(wheel)
    for name, points, closed in (("round", LOOP, True), ("past", HILL, False)):
        path = way(f"{name}_way", points, closed=closed, location=(6 * (not closed), 0, 0), path_duration=10)
        keyed(path.data, "eval_time", {5: 0.0, 9: 5.0})
        goes_on(path.data)
        runs(sheet(name), path, {}, use_fixed_location=False)


@scene(near=CHORDS)
def past_an_end():
    """Bug, fixed 2026-12-24: what a Follow Path takes past an end of an open curve goes straight
    on, where Maya's stands at that end: it was keyed."""
    hill = way("hill", HILL, tilts=(0.4, 0, 0, -0.5))
    runs(sheet("bare"), hill, {1: -0.3, 24: 1.5})
    own = sheet("own", location=(0.3, 0.2, 0.1))
    keyed(own, "rotation_euler", {1: (0, 0, 0), 24: (0.5, 0, 1)})
    runs(own, hill, {1: 0.2, 24: 1.6}, forward_axis="TRACK_NEGATIVE_X")
    runs(sheet("level"), hill, {1: 0.2, 24: 1.6}, use_curve_follow=False)
    slid = way("slid", HILL, "NURBS")
    keyed(slid, "location", {1: (0, 5, 0), 24: (1, 6, 1)})
    keyed(slid, "rotation_euler", {1: (0, 0, 0), 24: (0.2, 0.3, 1)})
    runs(sheet("carried"), slid, {1: -0.5, 24: 1.5})
    timed = way("timed", HILL, location=(6, 0, 0), path_duration=10)
    keyed(timed.data, "eval_time", {1: 0.0, 24: 23.0})
    runs(sheet("clocked"), timed, {}, use_fixed_location=False)


@scene(near=CHORDS)
def up_a_hill():
    """Bug, fixed 2026-12-24: what follows a curve that rises was keyed, or 92 degrees off, where
    the curve is twisted Blender's own way, *Minimum*, or by its tangent."""
    for at, twist in enumerate(("MINIMUM", "Z_UP", "TANGENT")):
        hill = way(f"hill_{twist}", HILL, location=(0, 3 * at, 0), twist_mode=twist, path_duration=100)
        keyed(hill.data, "eval_time", {1: 0.0, 24: 100.0})
        runs(sheet(f"on_{twist}"), hill, {}, use_fixed_location=False)


def hooked(curve, target, rows, name="", bone=""):
    """*target*, or its *bone*, holds the points *rows* of *curve* from where it stands."""
    hook = curve.modifiers.new(name or f"Hook-{bone or target.name}", "HOOK")
    hook.object, hook.subtarget = target, bone
    hook.vertex_indices_set(rows)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(1)
    held = target.matrix_world @ target.pose.bones[bone].matrix if bone else target.matrix_world
    hook.matrix_inverse = held.inverted() @ curve.matrix_world
    return hook


def grip(name, at, to):
    """An empty at *at* that goes *to* and turns."""
    held = link(name, location=at)
    keyed(held, "location", {1: at, 24: to})
    keyed(held, "rotation_euler", {1: (0, 0, 0), 24: (0.5, 0.2, 1.1)})
    return held


@scene(near=CHORDS)
def held_by_its_points():
    """Bug, fixed 2026-12-24: a curve hooks move stood still in Maya, and what ran down it, or lay
    along it, was keyed."""
    hill = way("hill", HILL, resolution_u=64)
    hooked(hill, grip("top", (1, 0.5, 0.3), (1, 1, 1.5)), range(3, 6))
    hooked(hill, grip("end", (3, 0, 0), (4, 1, 0.5)), range(6, 12))
    runs(sheet("rider"), hill, {1: 0.0, 24: 1.0})
    loop = way("loop", LOOP, closed=True, location=(0, 6, 0), rotation_euler=(0, 0, 0.4))
    hooked(loop, grip("last", (3, 4, 0.2), (3, 3, 1)), range(9, 12))
    runs(sheet("round"), loop, {1: 0.1, 24: 0.9})
    slid = way("slid", HILL, "NURBS", location=(0, 12, 0))
    keyed(slid, "location", {1: (0, 12, 0), 24: (1, 13, 0.5)})
    hooked(slid, grip("mid", (1, 12.5, 0.3), (1, 12, 1.5)), (1, 2))
    runs(sheet("carried"), slid, {1: 0.0, 24: 1.0}, use_curve_follow=False)
    cart = link("cart")  # and one its hook goes with, as a rig is moved whole
    keyed(cart, "location", {1: (0, 18, 0), 24: (1, 19, 0.5)})
    keyed(cart, "rotation_euler", {1: (0, 0, 0), 24: (0.2, 0, 0.8)})
    led, nose = way("led", HILL, "NURBS", parent=cart), grip("nose", (3, 0, 0), (3, 1, 1))
    nose.parent = cart
    hooked(led, nose, (2, 3))
    runs(sheet("driven"), led, {1: 0.0, 24: 1.0}, use_curve_follow=False)
    boned = way("boned", HILL, location=(6, 0, 0))
    hooked(boned, unkeyed(rig("Arm", location=(6, 0, 0))), range(3, 9), bone="b")
    keyed(bpy.data.objects["Arm"].pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 24: (0.7, 0, 0.3)})
    spine("bent", BENDS["bent"], (6, 6, 0))
    hooked(bpy.data.objects["bent_way"], grip("over", (6.2, 6.5, 1.2), (6.6, 6.9, 1.0)), range(6, 9))
    spine("taken", BENDS["bent"], (9, 6, 0), use_chain_offset=True)
    hooked(bpy.data.objects["taken_way"], grip("near", (9.2, 6.5, 1.2), (9.6, 6.9, 1.0)), range(6, 9))
    # Each handle its own, none turned by the rest: where that breaks it, Blender turns over its step on either
    # side, Maya at the point, so its steps are short.
    held = way("held", HILL, location=(6, 12, 0), twist_mode="Z_UP", resolution_u=64)
    bpy.context.view_layer.update()
    for point in held.data.splines[0].bezier_points:
        point.handle_left_type, point.handle_right_type = "ALIGNED", "FREE"
    hooked(held, grip("tip", (9, 12, 0), (9, 13, 1)), range(8, 12))
    runs(sheet("level"), held, {1: 0.0, 24: 1.0})


@scene(near=CHORDS)
def held_in_part():
    """Bug, fixed 2026-12-25: a hook at part strength, or whose strength plays, made a mesh of its
    curve, and what ran down it was keyed."""

    def moved(name, at, to):
        made = link(name)
        keyed(made, "location", {1: at, 24: to})
        return made

    hill, some = way("hill", HILL, resolution_u=24), moved("some", (1, 0.5, 0.3), (1, 1, 1.5))
    keyed(some, "scale", {1: (1, 1, 1), 24: (1, 2, 1.5)})
    hooked(hill, some, range(3, 6)).strength = 0.4
    runs(sheet("rider"), hill, {1: 0.0, 24: 1.0})
    parts, near = way("parts", HILL, "NURBS", location=(0, 6, 0)), moved("near", (3, 6, 0), (3, 7, 1.5))
    for row, strength in ((1, 1.0), (2, 0.6), (3, 0.25)):  # one cluster, its weights 3
        hooked(parts, near, (row,), "Hook-near").strength = strength
    runs(sheet("shared"), parts, {1: 0.0, 24: 1.0})
    plays, eased = way("plays", HILL, "NURBS", location=(0, 12, 0)), moved("eased", (3, 12, 1), (3, 13, 2.5))
    keyed(hooked(plays, eased, (2, 3)), "strength", {1: 0.0, 12: 1.0, 24: 0.3})
    runs(sheet("easing"), plays, {1: 0.0, 24: 1.0})


@scene(near=CHORDS)
def keyed_in_its_points():
    """Bug, fixed 2026-12-24: a curve its shape keys move stood still in Maya, and what ran down it
    was keyed."""
    hill = way("hill", HILL, resolution_u=64)
    bend, lift = shaped(hill, "bend", "lift")
    keyed(bend, "value", {1: 0.0, 12: 1.0, 24: 0.3})
    driven(lift, "value", "a", a=(control(amount={1: 0.0, 24: 1.0}), '["amount"]'))
    hooked(hill, grip("end", (3, 0, 0), (3, 1, 0.5)), range(9, 12))
    runs(sheet("rider"), hill, {1: 0.0, 24: 1.0})
    loop = way("loop", LOOP, closed=True, location=(0, 6, 0))
    keyed(shaped(loop, "wide")[0], "value", {1: 0.0, 24: 1.0})
    runs(sheet("round"), loop, {1: 0.1, 24: 0.9})
    slid = way("slid", HILL, "NURBS", location=(0, 12, 0))
    keyed(shaped(slid, "rise")[0], "value", {1: 0.0, 24: 1.0})
    runs(sheet("carried"), slid, {1: 0.0, 24: 1.0}, use_curve_follow=False)


def bent_by(name, at, count=(2, 3, 2), kind="KEY_LINEAR"):
    """The Lattice that bends a standing sheet *name* at *at*: ``(it, which of its points are on top)``."""
    data = bpy.data.lattices.new(f"{name}_by")
    cage = link(f"{name}_by", data, location=(at, 0, 0), scale=(2.2, 2.2, 2.2))
    for axis, points in zip("uvw", count):  # counted while an object holds it, it fills a unit cube
        setattr(data, f"points_{axis}", points)
        setattr(data, f"interpolation_type_{axis}", kind)
    sheet(name, 5, 1.4, location=(at, 0, 0), rotation_euler=(1.2, 0, 0.3)).modifiers.new("Lattice", "LATTICE").object = cage
    return cage, range(len(data.points) - count[0] * count[1], len(data.points))


@scene()
def lattices_whose_points_move():
    """Bug, fixed 2026-12-26: a mesh bent by a Lattice whose own points a hook, a shape key or a key
    moves was keyed on every frame in Maya, and the Lattice stood there still."""
    lid, top = bent_by("lid", 0)
    hooked(lid, grip("lifts", (0, 0, 1.1), (0.3, 0, 1.6)), top)
    soft, top = bent_by("soft", 4, (3, 3, 3), "KEY_BSPLINE")  # as Blender makes one
    slides = link("slides", location=(4, 0, 1))
    keyed(slides, "location", {1: (4, 0, 1), 24: (4.5, 0.2, 1.4)})
    hooked(soft, slides, top)
    for name, at, kind in (("face", 8, "KEY_LINEAR"), ("curve", 12, "KEY_BSPLINE"), ("face_and_lid", 16, "KEY_LINEAR")):
        cage, top = bent_by(name, at, kind=kind)
        cage.shape_key_add(name="Basis")
        smile = cage.shape_key_add(name="smile")
        for point in top:
            smile.data[point].co.x += 0.2 * point - 1.7
        keyed(smile, "value", {1: 0.0, 12: 1.0, 24: 0.2})
        if at == 16:
            hooked(cage, grip("pulls", (16, 0, 1.1), (16.2, 0, 1.5)), top[:3])
    dialed, top = bent_by("dialed", 24, kind="KEY_LINEAR")
    dialed.shape_key_add(name="Basis")
    wide = dialed.shape_key_add(name="wide")
    for point in top:
        wide.data[point].co.y += 0.4
    driven(wide, "value", "a * 0.5", a=(control(amount={1: 0.0, 12: 1.0, 24: 0.25}), '["amount"]'))
    beats, top = bent_by("beats", 20)
    for point in top[:2]:
        for frame, height in ((1, 0.5), (12, 0.9), (24, 0.3)):
            beats.data.points[point].co_deform.z = height
            beats.data.points[point].keyframe_insert("co_deform", index=2, frame=frame)


def spine(name, points, at=(0, 0, 0), count=3, long=(0.5,), **settings):
    """*count* bones that stand up, each as *long* in turn, laid along a curve through *points* which moves and turns."""
    curve = way(f"{name}_way", points, location=at)
    keyed(curve, "location", {1: at, 24: (at[0] + 0.3, at[1] + 0.5, at[2] + 0.2)})
    keyed(curve, "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0.3)})
    obj = link(name, bpy.data.armatures.new(name), location=at)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    for index in range(count):
        bone = obj.data.edit_bones.new(f"{name}_{index}")
        above = sum(long[at % len(long)] for at in range(index))
        bone.head, bone.tail = (0, 0, above), (0, 0, above + long[index % len(long)])
        if index:
            bone.parent, bone.use_connect = obj.data.edit_bones[f"{name}_{index - 1}"], True
    bpy.ops.object.mode_set(mode="OBJECT")
    held_by(obj.pose.bones[f"{name}_{count - 1}"], "SPLINE_IK", target=curve, chain_count=count, **settings)
    return obj


#: None runs straight: Blender turns a bone in line with its parent to 3.5e-4 only.
BENDS = {"lies": ((0, 0, 0), (0.15, 0.05, 0.75), (0, 0.3, 1.45)), "long": ((0, 0, 0), (0.4, 0, 1.5), (0, 0.3, 3)), "bent": ((0, 0, 0), (0.7, 0, 0.7), (0.2, 0.5, 1.2)), "short": ((0, 0, 0), (0.3, 0, 0.4), (0, 0.4, 0.7))}


@scene(near=CHORDS)
def laid_along_a_bend():
    """Bug, fixed 2026-12-24: a chain laid along a curve that does not stand as it rests was keyed,
    or up to 25 cm off at home. (A bone that crosses its curve's end is keyed yet: Blender lets it
    go by how much of it is past.)"""
    for row, (sized, settings) in enumerate({"fit": {}, "kept": {"y_scale_mode": "NONE"}, "own": {"y_scale_mode": "BONE_ORIGINAL"}}.items()):
        for at, (name, points) in enumerate(BENDS.items()):
            if name != "short" or not row:
                spine(f"{name}_{sized}", points, (3 * at, 3 * row, 0), **settings)


@scene(near=CHORDS)
def laid_along_from_its_root():
    """Bug, fixed 2026-12-24: a chain that lies as its curve does from where it stands itself
    (*Chain Offset*) was keyed."""
    for row, (sized, settings) in enumerate({"fit": {}, "kept": {"y_scale_mode": "NONE"}}.items()):
        for at, (name, points) in enumerate(BENDS.items()):
            if name == "short" and row:
                continue
            obj = spine(f"{name}_{sized}", points, (3 * at, 3 * row, 0), use_chain_offset=True, **settings)
            if at % 2:
                keyed(obj, "location", {1: (3 * at, 3 * row, 0), 24: (3 * at - 0.5, 3 * row, 0.4)})
                keyed(obj, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.2, 0.5)})
            elif row:
                first = obj.pose.bones[0]
                keyed(first, "location", {1: (0, 0, 0), 24: (0.3, 0.2, 0.1)})


@scene(near=CHORDS)
def laid_along_and_sized():
    """Chains a Spline IK sizes across too, by one over how it fits them along the curve or to keep their
    volume, and ones whose joints it stands evenly along it, whatever the lengths of their bones."""
    for at, (name, settings) in enumerate(
        {
            "across": {"xz_scale_mode": "INVERSE_PRESERVE"}, "volume": {"xz_scale_mode": "VOLUME_PRESERVE"}, "bulged": {"xz_scale_mode": "VOLUME_PRESERVE", "bulge": 1.6},
            "even": {"use_even_divisions": True}, "both": {"use_even_divisions": True, "xz_scale_mode": "VOLUME_PRESERVE"},
        }.items()
    ):  # fmt: skip
        spine(name, BENDS["bent"], (3 * at, 0, 0), long=(0.3, 0.7, 0.4), **settings)


@scene(free=("Part:up", "Part:lo", "Past:up", "Past:lo"))
def solved_in_part():
    """IKs taken in part, one with no pole by a number, one with a pole by keys; one on a bone past those it
    turns; and one whose pole angle is keyed."""
    for at, name in enumerate(("Part", "Fades", "Past", "Poled")):
        leg = link(name, bpy.data.armatures.new(name), location=(2 * at, 0, 0))
        boned(leg, up=((0, 0, 2), (0, -0.2, 1), None), lo=((0, -0.2, 1), (0, 0, 0), "up"), goal=((0, 0.2, 0), (0, 0.2, 0.3), None), knee=((0, -1, 1), (0, -1.3, 1), None))
        if name == "Past":
            boned(leg, toe=((0, 0, 0), (0, 0.3, 0), "lo"))
        bones = unkeyed(leg).pose.bones
        keyed(bones["goal"], "location", {1: (0, 0, 0), 12: (0.3, 0.6, 0.4), 24: (-0.2, 0.3, 0.2)})
        solve = held_by(bones["toe" if name == "Past" else "lo"], "IK", target=leg, subtarget="goal", chain_count=3 if name == "Past" else 2, use_tail=name != "Past")
        if name in ("Fades", "Poled"):
            solve.pole_target, solve.pole_subtarget, solve.pole_angle = leg, "knee", -1.57
        if name == "Part":
            solve.influence = 0.6
            keyed(bones["up"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0)})
        elif name == "Fades":
            keyed(solve, "influence", {1: 0.0, 12: 1.0, 24: 0.3})
        elif name == "Poled":
            keyed(solve, "pole_angle", {1: -1.57, 24: -0.5})


@scene()
def aimed_past_a_rider():
    """Bug, fixed 2026-12-27: an aim at a node that hangs under one a later record moves (a mirror on a
    bike's bone that looks at the rider's chest, the rider's hips held by the bike) was built before
    that one, measured 2 m off, and keyed every frame."""
    bike, rider = unkeyed(rig("Bike")), unkeyed(rig("Rider", location=(0, 1, 0)))
    keyed(bike.pose.bones["a"], "location", {1: (0, 0, 0), 12: (0.2, 0.4, 0), 24: (0, 1, 0.1)})
    keyed(bike.pose.bones["side"], "rotation_euler", {1: (0, 0, 0), 10: (0, 0.5, 0), 24: (0, -0.4, 0)})
    hips = held_by(rider.pose.bones["a"], "CHILD_OF", target=bike, subtarget="a")
    hips.inverse_matrix = bike.data.bones["a"].matrix_local.inverted()
    mirror = sheet("mirror", 2, 0.2, location=(1.3, 0.1, 1.1))
    on_bone(mirror, bike, "side")
    held_by(mirror, "TRACK_TO", target=rider, subtarget="b", track_axis="TRACK_Y", up_axis="UP_Z")


@scene()
def watching_from_a_bone():
    """Bug, fixed 2026-12-27: a Damped Track on an object that hangs on a bone (an eye, a turret) was
    turned from the bone's own axes, not its joint's: 20 cm off, so keyed every frame."""
    head, seen = rig("Head"), link("seen", location=(3, -2, 1))
    keyed(seen, "location", {1: (3, -2, 1), 12: (1, -4, 3), 24: (-2, -3, 0.5)})
    for name, settings in (("bare", {}), ("turned", {"rotation_euler": (0.3, 0.5, 0.1)})):
        eye = sheet(name, 2, 0.2, **settings)
        eye.parent, eye.parent_type, eye.parent_bone = head, "BONE", "c"
        held_by(eye, "DAMPED_TRACK", target=seen, track_axis="TRACK_X")
    kept = sheet("kept", 2, 0.2, location=(0.1, -0.3, 1.3))
    on_bone(kept, head, "b")
    held_by(kept, "DAMPED_TRACK", target=seen, track_axis="TRACK_NEGATIVE_Y")


@scene()
def hung_on_a_turned_one():
    """Bug, fixed 2026-12-27: what a person parents (Ctrl+P) to a turned object, or to a bone, holds the
    turn in its parent inverse. Folded into the node's own channels, one key a person set became
    several on every axis; a driver of one channel, or one that read one, was keyed every frame;
    and a limit was left off, up to 37 degrees and 21 cm from there."""
    from mathutils import Matrix

    knob = link("knob")
    keyed(knob, "location", {1: (0, 0, 0), 12: (0.8, 0, 0), 24: (0.3, 0, 0)})
    arm = unkeyed(rig("Crane"))
    keyed(arm.pose.bones["b"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0.3)})
    leaned = link("leaned", location=(3, 1, 0), rotation_euler=(0.5, 0.3, 0.9))
    for name, at, parent in (("leaned", (3, 2, 1), leaned), ("boned", (0.3, 0.1, 1.5), arm)):
        made = {part: sheet(f"{part} {name}", 2, 0.3, location=at) for part in ("keyed", "driven", "read", "limited", "copying")}
        for obj in made.values():
            under(obj, parent)
            if parent == arm:
                obj.parent_type, obj.parent_bone, bone = "BONE", "b", arm.pose.bones["b"]
                obj.matrix_parent_inverse = (arm.matrix_world @ bone.matrix @ Matrix.Translation((0, bone.length, 0))).inverted()
        keyed(made["keyed"], "rotation_euler", {1: (0, 0, 0), 24: (0, 0, 1.2)})
        driven(made["driven"], "rotation_euler", "way", 2, way=(knob, "location[0]"))
        made["read"].rotation_euler.z = 0.4
        driven(link(f"reader {name}", location=(5, 0, 0)), "location", "way * 2", 2, way=(made["read"], "rotation_euler[2]"))
        keyed(made["limited"], "location", {1: tuple(made["limited"].location), 24: tuple(made["limited"].location + Vector((1, 0, 0.5)))})
        held_by(made["limited"], "LIMIT_LOCATION", use_max_x=True, max_x=made["limited"].location.x + 0.4, owner_space="LOCAL", use_transform_limit=True)
        keyed(made["copying"], "rotation_euler", {1: (0, 0, 0), 24: (0.8, 0, 0)})
        held_by(made["copying"], "COPY_ROTATION", target=leaned, influence=0.5)


@scene()
def hung_under_a_held_one():
    """What hangs under an object that constraints hold in part counts from where the file states that one,
    by its own channels, not from where they stand it: a still frame measured off the latter had its
    keys fit anew and its driver keyed every frame (2026-12-27, in the making of the scene before)."""
    lead, car = link("lead", rotation_euler=(0.3, 0.5, 1.2)), link("car")
    keyed(lead, "rotation_euler", {1: (0.3, 0.5, 1.2), 24: (1, 0, -0.5)})
    keyed(car, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.1, 0.2)})
    arm = sheet("arm", 2, 0.5, location=(3, 0, 0))
    keyed(arm, "rotation_euler", {1: (0, 0, 0), 24: (0, 0.6, 0)})
    held_by(arm, "COPY_ROTATION", target=lead, influence=0.5)
    wishbone, aim = sheet("wishbone", 2, 0.4, location=(0.4, 0, 0), scale=(2, 0.3, 0.2)), link("aim", location=(0.2, 0.3, 1))
    wishbone.parent = aim.parent = car
    keyed(wishbone, "rotation_euler", {1: (0, 0, 0), 24: (0, 0.5, 0)})
    hub = link("hub", location=(0.2, 0, 0))
    hub.parent = wishbone
    held_by(hub, "COPY_ROTATION", target=car)
    held_by(hub, "LOCKED_TRACK", target=aim, track_axis="TRACK_X", lock_axis="LOCK_Z", influence=0.3)
    for parent in (arm, hub):
        kid, dial = sheet(f"kid of {parent.name}", 2, 0.2, location=(0, 1, 0)), sheet(f"dial of {parent.name}", 2, 0.2, rotation_euler=(0, math.pi / 2, 0))
        kid.parent = dial.parent = parent
        keyed(kid, "rotation_euler", {1: (0, 0, 0), 24: (0, 0, 1)})
        driven(dial, "rotation_euler", "-way", 0, way=(lead, "rotation_euler[0]"))


def reaching(name, goal, **settings):
    """An armature called *name*: hips, a chest, an arm of two bones that an IK takes to the bone "hand"
    at *goal*, its elbow to a pole of its own."""
    arm = link(name, bpy.data.armatures.new(name), **settings)
    bones = boned(arm, hips=((0, 0, 1), (0, 0, 1.2), None), chest=((0, 0, 1.2), (0, 0.05, 1.9), "hips"), upper=((0.2, 0, 1.9), (0.6, 0.05, 1.7), "chest"), lower=((0.6, 0.05, 1.7), (1, 0, 1.6), "upper"), hand=(goal, (goal[0] + 0.3, *goal[1:]), None), elbow=((0.6, 0.8, 1.7), (0.6, 1, 1.7), None))
    unkeyed(arm)
    held_by(bones["lower"], "IK", target=arm, subtarget="hand", pole_target=arm, pole_subtarget="elbow", pole_angle=-1.2, chain_count=2)
    return arm, bones


@scene()
def seated():
    """Bug, fixed 2026-12-27: an IK on an arm whose hips and hand other constraints move (a driver held to
    a seat, a hand to its wheel) came home keyed every frame: where its joints landed was told by a
    solve from hips, for a goal, that each stood where no constraint had moved it."""
    seat, wheel = sheet("Seat", 2, 0.4), sheet("Wheel", 2, 0.3, location=(0.1, -0.6, 0.8))
    keyed(seat, "location", {1: (0, 0.2, 0.8), 12: (0.3, 0.4, 0.8), 24: (0, 1, 1)})
    keyed(seat, "rotation_euler", {1: (0, 0, 0), 24: (0, 0.2, 0.6)})
    wheel.parent = seat
    keyed(wheel, "rotation_euler", {1: (0, 0, 0), 12: (0, 0.5, 0), 24: (0, -0.4, 0)})
    _arm, bones = reaching("Driver", (1, 0, 1.6))
    bpy.context.scene.frame_set(24)  # held where they stood there: at the frame the file opens on, elsewhere
    for bone, held in (("hips", seat), ("hand", wheel)):
        held_by(bones[bone], "CHILD_OF", target=held).inverse_matrix = held.matrix_world.inverted()


@scene(near=3e-3)
def out_of_reach():
    """Bug, fixed 2026-12-27: an IK whose goal was out of its reach as the file was saved, its chain
    straight, lost the turn of its plane, which the joints' places do not show: 117 cm off by its
    axes, so keyed every frame."""
    _arm, bones = reaching("Far", (1, 0, 1.6))
    keyed(bones["hand"], "location", {1: (0.9, 0, -0.8), 12: (-0.3, 0, 0), 24: (-0.2, 0.2, 0.1)})


@scene(frames=(1, 6, 9.5, 12, 24))
def switched():
    """Bug, fixed 2026-12-27: an arm that goes over from its FK bones to its IK ones, by one switch, was
    keyed every frame, there and home: its elbow followed the IK's joint by the axes that joint had
    before the solve was given its own. With the switch left at FK nothing said so, and it stood 157
    degrees off once turned to IK."""
    arm, bones = reaching("Switch", (1, 0, 1.6))
    keyed(bones["hand"], "location", {1: (-0.1, 0, 0), 12: (-0.3, 0.2, 0.1), 24: (-0.2, 0.2, 0.1)})
    rests = {"upper": ((0.2, 0, 1.9), (0.6, 0.05, 1.7), "chest"), "lower": ((0.6, 0.05, 1.7), (1, 0, 1.6), "upper")}
    for kind in ("fk", "arm"):
        unkeyed(arm)
        boned(arm, **{f"{kind}_{name}": (head, tail, parent if parent == "chest" else f"{kind}_{parent}") for name, (head, tail, parent) in rests.items()})
    unkeyed(arm)
    for name in rests:
        keyed(arm.pose.bones[f"fk_{name}"], "rotation_euler", {1: (0, 0, 0), 12: (0.4, 0.1, 0.5), 24: (0, 0.2, -0.2)})
        for kind in ("fk_", ""):
            follows = held_by(arm.pose.bones[f"arm_{name}"], "COPY_TRANSFORMS", target=arm, subtarget=kind + name)
        driven(follows, "influence", "k", k=(arm, '["ik"]'))
    keyed(arm, '["ik"]', {1: 0.0, 6: 0.0, 12: 1.0, 24: 1.0})


@scene()
def driven_from_nothing():
    """Bug, fixed 2026-12-27: what stood at no size as the file was saved, to pop in later, had its drivers
    refused ("no one attribute holds it"), and what hung under it or followed it keyed with it; and a
    driver on a bone drawn in so (a claw) came home on another of its axes, unsaid."""
    hand = control(amount={1: 0.0, 12: 0.8, 24: 0.3})
    pop = sheet("Pop", 2, 0.4, location=(2, 0, 0), rotation_euler=(0.2, 0.1, 0))
    keyed(pop, "scale", {1: (0, 0, 0), 8: (1.2, 1.2, 1.2), 12: (1, 1, 1)})
    kid = sheet("Kid", 2, 0.2, location=(0, 0, 0.3), parent=pop)
    for moved, index in ((pop, 2), (kid, 0)):
        driven(moved, "rotation_euler", "a * 2", index, a=(hand, '["amount"]'))
    held_by(sheet("Tag", 2, 0.2), "COPY_LOCATION", target=kid)
    grown = sheet("Grown", 2, 0.4, location=(3, 0, 0))
    for index in range(3):
        driven(grown, "scale", "a", index, a=(hand, '["amount"]'))
    paw = link("Paw", bpy.data.armatures.new("Paw"))
    bones = boned(paw, palm=((0, 0, 0), (0, 0.3, 0), None), claw=((0, 0.3, 0), (0, 0.5, 0.05), "palm"), tip=((0, 0.5, 0.05), (0, 0.6, 0), "claw"))
    unkeyed(paw)
    keyed(bones["claw"], "scale", {1: (0, 0, 0), 8: (1, 1, 1)})
    driven(bones["claw"], "rotation_euler", "a", 0, a=(hand, '["amount"]'))
    held_by(bones["tip"], "DAMPED_TRACK", target=pop)


@scene()
def corrected():
    """Bug, fixed 2026-12-27: a driver that reads an angle (*Auto Euler*) of a bone or an object that
    turns by a quaternion, as every bone made in Blender does, a corrective shape's most of all, was
    refused ("no one attribute holds it") and keyed."""
    arm = link("Arm", bpy.data.armatures.new("Arm"))
    fore = boned(arm, upper=((0, 0, 0), (0.1, 0, 0.5), None), fore=((0.1, 0, 0.5), (0.5, 0.1, 0.7), "upper"))["fore"]
    keyed(fore, "rotation_quaternion", {1: (1, 0, 0, 0), 12: (0.9, 0.4, 0.15, -0.1), 24: (0.95, -0.15, 0.25, 0.05)})
    sleeve = sheet("Sleeve", 2, 0.4)
    (fix,) = shaped(sleeve, "elbow")
    driven(fix, "value", "max(0, a * 0.8)", a=(arm, "fore", "ROT_X"))
    knob = sheet("Knob", 2, 0.2, location=(1, 0, 0), rotation_mode="AXIS_ANGLE")
    keyed(knob, "rotation_axis_angle", {1: (0, 0, 0, 1), 24: (1.2, 0, 0, 1)})
    dial = sheet("Dial", 2, 0.2, location=(2, 0, 0))
    driven(dial, "rotation_euler", "a", 1, a=(arm, "fore", "ROT_Z"))
    turn = driven(dial, "location", "a", 2, a=(knob, "", "ROT_Z"))
    turn.driver.variables[0].targets[0].transform_space = "WORLD_SPACE"


@scene(free=("Leg:shin", "Leg:DEF-shin", "Boot points"))
def copied_off_a_free_leg():
    """Bug, fixed 2026-12-27: the bones that copy a leg no pole holds (which each app bends its own way,
    said and left live), and a boot that copies its knee, were held to where they stood here:
    "diverged", and the leg keyed with them."""
    leg = link("Leg", bpy.data.armatures.new("Leg"))
    chain = {"thigh": ((0, 0, 0.8), (0, -0.05, 0.4), "hip"), "shin": ((0, -0.05, 0.4), (0, 0, 0), "thigh")}
    copies = {f"DEF-{name}": (head, tail, above if above == "hip" else f"DEF-{above}") for name, (head, tail, above) in chain.items()}
    bones = boned(leg, hip=((0, 0, 1), (0, 0, 0.8), None), foot=((0, 0.3, 0), (0, 0.4, 0), None), **chain, **copies)
    unkeyed(leg)
    keyed(bones["foot"], "location", {1: (0, 0, 0), 12: (0.1, 0.1, 0.3), 24: (0, 0.2, 0.1)})
    held_by(bones["shin"], "IK", target=leg, subtarget="foot", chain_count=2)
    for name in chain:
        held_by(bones[f"DEF-{name}"], "COPY_TRANSFORMS", target=leg, subtarget=name)
    held_by(sheet("Boot", 2, 0.2, location=(1, 0, 0)), "COPY_ROTATION", target=leg, subtarget="shin")


@scene()
def read_as_it_stands():
    """Bug, fixed 2026-12-27: a driver that reads the turn of a bone, or the place of an object, as a
    constraint or an IK leaves it read the channel beneath: refused, and what moves it keyed
    with it; or home with four hidden empties for it."""
    arm = link("Arm", bpy.data.armatures.new("Arm"))
    bones = boned(arm, upper=((0, 0, 0), (0.1, 0, 0.5), None), fore=((0.1, 0, 0.5), (0.5, 0.1, 0.7), "upper"), led=((1, 0, 0), (1, 0.3, 0.2), None))
    unkeyed(arm)
    keyed(bones["led"], "rotation_euler", {1: (0, 0, 0), 12: (0.8, 0.3, -0.2), 24: (-0.3, 0.5, 0.1)})
    held_by(bones["fore"], "COPY_ROTATION", target=arm, subtarget="led", owner_space="LOCAL", target_space="LOCAL")
    driven(sheet("Dial", 2, 0.2, location=(2, 0, 0)), "rotation_euler", "a", 0, a=(arm, "fore", "ROT_X"))
    lead = sheet("Lead", 2, 0.2)
    keyed(lead, "location", {1: (0, 0, 0), 12: (1, 0.5, 0), 24: (0, 1, 1)})
    keyed(lead, "rotation_euler", {1: (0, 0, 0), 24: (0, 0, 1)})
    rider = sheet("Rider", 2, 0.2, location=(1, 0, 0))
    held_by(rider, "CHILD_OF", target=lead)
    reads = driven(sheet("Gauge", 2, 0.2, location=(3, 0, 0)), "location", "a", 2, a=(rider, "", "LOC_X"))
    reads.driver.variables[0].targets[0].transform_space = "WORLD_SPACE"


@scene()
def read_beneath():
    """Bug, fixed 2026-12-27: a driver that reads a control's own channel (its property) beneath a
    constraint read what the constraint makes of it, for Maya's own writes over the channel; a
    corrective shape played so was up to 40 cm off, unsaid."""
    lead = sheet("Lead", 2, 0.2, location=(1, 1, 1))
    keyed(lead, "rotation_euler", {1: (0, 0, 0), 12: (0.8, 0.3, -0.2), 24: (-0.3, 0.5, 0.1)})
    for at, (kind, path, index, settings) in enumerate(
        (("COPY_LOCATION", "location", 0, {"influence": 0.5}), ("COPY_ROTATION", "rotation_euler", 1, {}), ("TRACK_TO", "rotation_euler", 1, {}), ("CHILD_OF", "location", 0, {}))
    ):
        control = sheet(f"Control{at}", 2, 0.2)
        keyed(control, "location", {1: (0, 0, 0), 12: (0.8, 0.2, 0), 24: (0.4, 0, 0)})
        keyed(control, "rotation_euler", {1: (0, 0, 0), 24: (0.5, 1, 0.7)})
        held_by(control, kind, target=lead, **settings)
        (fix,) = shaped(sheet(f"Sleeve{at}", 2, 0.4, location=(2 + at, 0, 0)), "bent")
        driven(fix, "value", "a", a=(control, f"{path}[{index}]"))


@scene()
def turned_in_a_lean():
    """Bug, fixed 2026-12-27: a Copy Rotation or an aim on what hangs under an unevenly sized parent that
    turns (a hub on a wishbone) was refused, for Maya's own tells its turn in there, which leans:
    keyed, and what hung on it up to 32 cm off at home."""
    body = sheet("Body", 2, 0.5, scale=(1, 2, 0.6))
    keyed(body, "rotation_euler", {1: (0, 0, 0), 12: (0.4, 0.6, 0.2), 24: (0, -0.5, 1)})
    lead = sheet("Lead", 2, 0.2)
    keyed(lead, "location", {1: (2, 0, 1), 24: (1, 1, 2)})
    keyed(lead, "rotation_euler", {1: (0, 0, 0), 12: (0.8, 0.3, -0.2), 24: (-0.3, 0.5, 1)})
    for at, (kind, settings) in enumerate((("COPY_ROTATION", {}), ("COPY_ROTATION", {"influence": 0.5}), ("TRACK_TO", {"track_axis": "TRACK_X", "up_axis": "UP_Z"}), ("DAMPED_TRACK", {}))):
        hub = sheet(f"Hub{at}", 2, 0.2, location=(0.4, 0.3, 0.2 * at), parent=body)
        held_by(hub, kind, target=lead, **settings)
        sheet(f"Kid{at}", 2, 0.1, location=(0, 0.3, 0), parent=hub)


@scene()
def switched_by_its_eye():
    """Bug, fixed 2026-12-27: a constraint switched off and on by the eye in its header
    (``enabled``; its ``mute`` always went) baked what it moves."""
    lead, hand = sheet("Lead", 2, 0.2), sheet("Hand", 2, 0.2, location=(-1, 0, 0))
    keyed(lead, "location", {1: (0, 0, 0), 12: (1, 0, 0.5), 24: (0, 1, 0)})
    keyed(hand, "location", {1: (-1, 0, 0), 12: (-1, 1, 0), 24: (-1, 0, 0)})
    for at, (kind, settings) in enumerate((("COPY_LOCATION", {"influence": 0.7}), ("CHILD_OF", {}), ("TRACK_TO", {}))):
        eyed = sheet(f"Eyed{at}", 2, 0.2, location=(1, 2 + at, 0))
        driven(held_by(eyed, kind, target=lead, **settings), "enabled", "a > 0.5", a=(hand, "location[1]"))


@scene()
def aimed_before_it_is_placed():
    """Bug, fixed 2026-12-27: an aim ahead of the constraint that places its owner, which Blender turns
    from where that stood before, was baked ("diverged"): Maya's own aims from where it is placed."""
    lead, goal = sheet("Lead", 2, 0.2), sheet("Goal", 2, 0.2)
    keyed(lead, "location", {1: (1, 2, 0), 24: (3, 1, 1)})
    keyed(goal, "location", {1: (0, 0, 0), 12: (1, 0, 0.5), 24: (0, 1, 0)})
    for at, kind in enumerate(("TRACK_TO", "DAMPED_TRACK")):
        aimed = sheet(f"Aimed{at}", 2, 0.2, location=(2, 2 + at, 0))
        held_by(aimed, kind, target=goal)
        held_by(aimed, "COPY_LOCATION", target=lead, influence=0.5)


@scene()
def tracked_and_sized_below_zero():
    """Bug, fixed 2026-12-28: a Track To on what its own size mirrors along Y, Z or all three axes was
    baked ("it would stand 200 cm"): Blender draws nothing mirrored that one turns, in the world, and
    the aim's axes were told as if it did. A parent inverse may mirror it as well: what is parented
    with its place kept under a mirrored parent."""
    lead, over = sheet("Lead", 2, 0.2), sheet("Over", 2, 0.2, location=(0, 0, 1), scale=(1, -1, 1))
    keyed(lead, "location", {1: (0, 0, 0), 12: (0.4, 0.3, 0.2), 24: (0.9, -0.3, 0.4)})
    armature = rig("Tail")
    for at, size in enumerate(((-1, 1, 1), (1, -1, 1), (1, 1, -1), (-1, -1, -1), (-1, -1, 1), (1, 1, 1))):
        for name, parent in (("Free", None), ("Hung", over)):
            held_by(sheet(f"{name}{at}", 2, 0.2, location=(1 + at, 2, 0), scale=size, parent=parent), "TRACK_TO", target=lead, track_axis="TRACK_X", up_axis="UP_Z")
        kept = sheet(f"Kept{at}", 2, 0.2, location=(1 + at, 3, 0), scale=size, parent=over)
        kept.matrix_parent_inverse = over.matrix_basis.inverted()
        held_by(kept, "TRACK_TO", target=lead, track_axis="TRACK_X", up_axis="UP_Z")
    armature.pose.bones["side"].scale = (1, -1, 1)
    held_by(armature.pose.bones["side"], "TRACK_TO", target=lead, track_axis="TRACK_Y", up_axis="UP_Z")


@scene()
def numbered_as_they_were():
    """Bug, fixed 2026-12-29: the number at the end of a constraint's name was taken for one Blender gives
    again, wherever it stood: a name cut to make room for its number (Blender's hold 63 bytes) came
    home short, and those left when the first of their name was removed were numbered anew."""
    lead, other = sheet("Lead", 2, 0.2), sheet("Other", 2, 0.2, location=(2, 0, 0))
    keyed(lead, "location", {1: (0, 0, 0), 24: (0.6, 0.3, 0.2)})
    keyed(lead, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.2, 0.9)})
    keyed(other, "rotation_euler", {1: (0, 0, 0), 24: (0, 1, 0.4)})
    pairs = (("x" * 63, "x" * 59 + ".001"), ("Copy Location.001", "Copy Location.002"), ("grip", "grip.002"), ("grip.001", "grip"), ("Copy Location", "Copy Location.001"))
    for at, names in enumerate(pairs):
        for owner in (sheet(f"Kid{at}", 2, 0.3, location=(0, at, 1)), rig(f"Tail{at}", location=(4, at, 0)).pose.bones["side"]):
            for name, target, influence in zip(names, (lead, other), (1.0, 0.4)):
                held_by(owner, "COPY_LOCATION", target=target, influence=influence).name = name
    for at, (kind, name, settings) in enumerate((("COPY_ROTATION", "turn.003", {}), ("TRACK_TO", "Track To.001", {"track_axis": "TRACK_X", "up_axis": "UP_Z"}), ("CHILD_OF", "hold.012", {}), ("COPY_TRANSFORMS", "Copy Transforms.004", {}))):
        for share in (1.0, *([0.5] if kind != "TRACK_TO" else [])):
            kid = sheet(f"One{at}{share == 1.0:d}", 2, 0.3, location=(8, at, 1 + share))
            held_by(kid, kind, target=lead, influence=share, **settings).name = name


@scene()
def drawn_by_other_names():
    """Bugs, fixed 2026-12-28: data called otherwise than its object came home by the object's name (a
    light's, a lattice's, an armature's) or as Maya spells it (``1st mesh``: ``_1st_mesh``), 2026-12-29
    numbered where a node of Maya's own has its name (``lambert1``); and the choices of a property
    known by their words alone, with nothing said of any."""
    hill = way("hill", HILL)
    sheet("Shaded", 2, 0.3, location=(0, 3, 0)).data.name = "lambert1"
    held = [sheet("Kid", 2, 0.3), sheet("Kid.door", 2, 0.3, location=(1, 0, 0)), sheet("Twin", 2, 0.3, location=(2, 0, 0)), hill, rig("Tail"), rig("Arm")]
    held += [link(f"{kind}Of", getattr(bpy.data, kind).new("x", *more), location=(at, 3, 0)) for at, (kind, *more) in enumerate((("lights", "POINT"), ("lights", "SUN"), ("cameras",), ("lattices",)))]
    for obj, name in zip(held, ("1st mesh", "Kid.door", "plain", "a hill", "bones of it", "Arm", "a lamp", "sunOf it", "eye of it", "a cage")):
        obj.data.name = name
    twin = link("Second", held[2].data, location=(4, 0, 0))
    twin["space"] = 5
    twin.id_properties_ui("space").update(items=[("WORLD", "World", "Rides nothing", 0), ("CHEST_X", "Chest: the bone", "", 5)])


@scene()
def data_told_by_our_own_words():
    """Bug, fixed 2026-12-29: a property a person gave a block of data under a word that is a writer's own
    in Maya (`givenName`), or a short name of Maya's (`v`), was lost, or named the data."""
    skin, net = paint("Skin", (0.2, 0.5, 0.8)), bpy.data.collections.new("Kept")
    bpy.context.scene.collection.children.link(net)
    held = [sheet("Box", 2, 0.3), way("Way", [(0, 0, 0), (1, 0, 0.2), (2, 0, 0)], kind="POLY"), rig("Arm")]
    held += [link(name, getattr(bpy.data, kind).new(name, *more), location=(at, 3, 0)) for at, (name, kind, *more) in enumerate((("Lamp", "lights", "POINT"), ("Eye", "cameras")))]
    held[0].data.materials.append(skin)
    net.objects.link(held[0])
    held[0].data.name, held[4].data.name = "box_data", "eye_data"
    for at, owner in enumerate((*(obj.data for obj in held), skin, net)):
        for number, name in enumerate(("givenName", "sharedData", "constraintStack", "v", "io", "plain one")):
            owner[name] = 10.0 * at + number
        if at != 3:  # a statement of a light holds its numbers alone
            owner.id_properties_ui("plain one").update(min=0.0, max=90.0, description="A word of its own")
    held[0].data["givenName"], held[4].data["givenName"] = "box data", "eye data"  # which Maya spells as each is called


@scene()
def data_told_by_maya_s_words():
    """Bug, fixed 2026-12-29: a number a person gave a light, a material or a mesh by a name of Maya's own
    there set Maya's (a cone by `ca`, an opacity), or was lost (`face`)."""
    skin = paint("Skin", (0.2, 0.5, 0.8))
    box, lamps = sheet("Box", 2, 0.3), [link(kind, bpy.data.lights.new(kind, kind), location=(at, 3, 2)) for at, kind in enumerate(("SPOT", "AREA", "SUN", "POINT"))]
    box.data.materials.append(skin)
    box.data.name = "box_data"
    lamps[0].data.spot_size, lamps[1].data.shape = math.radians(50.0), "DISK"
    for at, owner in enumerate((box.data, skin, *(lamp.data for lamp in lamps))):
        for number, name in enumerate(("ca", "pa", "dro", "coneAngle", "intensity", "opacity", "base", "face", "outMesh", "worldMatrix")):
            owner[name] = 10.0 * at + number + 2.0
        if owner is not box.data:  # of a mesh a setting, three numbers: one alone is refused, and said
            owner["color"] = 7.0


@scene()
def texts_called_as_descriptions():
    """Bug, fixed 2026-12-29: a text a person called as Maya's attribute for the description of another
    property (`grip_description` beside `grip`) was taken for that, and came home as one."""
    owner, lamp = sheet("Holder"), link("Lamp", bpy.data.lights.new("Lamp", "POINT"), location=(2, 0, 0))
    for held in (owner, owner.data, lamp.data):
        held["grip"], held["grip_description"], held["arm length"], held["arm length_description"] = 0.5, "Said by a person", 2.0, "So is this"
        held["reach_description"] = "Of nothing here"
    owner.id_properties_ui("grip").update(min=0.0, max=1.0, description="Told by Blender")
    owner["mode"], owner["mode_choices"] = 1, "not a list"


@scene(given_up=("Own", "Under"))
def aimed_in_part_and_mirrored():
    """Bug, fixed 2026-12-29: a constraint Maya's form of which was found to stand elsewhere, taken in part, came
    home as keys with nothing said. Of a Track To on what is mirrored, taken in part, Maya has none: Blender
    mixes the mirrored place with the one it aims, a fifth of the size at 0.6."""
    lead, top = sheet("Lead", 2, 0.2), sheet("Top", 2, 0.2, location=(0, 0, 3), scale=(-1, 1, 1))
    keyed(lead, "location", {1: (0, 0, 0), 12: (0.4, 0.3, 0.2), 24: (0.9, -0.3, 0.4)})
    for name, parent, size in (("Own", None, (-1, 1, 1)), ("Under", top, (1, 1, 1)), ("Plain", None, (1, 1, 1))):
        kid = sheet(name, 2, 0.3, location=(3, 2, 0), scale=size, rotation_euler=(0.1, 0.2, 0.3))
        kid.parent = parent
        held_by(kid, "TRACK_TO", target=lead, track_axis="TRACK_X", up_axis="UP_Z", influence=0.6)


@scene()
def limits_in_their_order():
    """Bug, fixed 2026-12-28: a node's own limits, Maya's own there, came home in Maya's order and by
    Blender's names, with *Affect Transform* off."""
    square = boned(link("Post", bpy.data.armatures.new("Post")), post=((0, 0, 0), (0, 0, 1), None))["post"]
    kinds = {"LIMIT_SCALE": dict(use_max_x=True, max_x=1.1), "LIMIT_ROTATION": dict(use_limit_z=True, max_z=0.4), "LIMIT_LOCATION": dict(use_max_x=True, max_x=0.3)}
    for at, (first, *others) in enumerate(itertools.permutations(kinds)):
        kid = sheet(f"Kid{at}", 2, 0.3, location=(0, 2 * at, 0))
        keyed(kid, "location", {1: (0, 2 * at, 0), 24: (1, 2 * at, 0.4)})
        keyed(kid, "rotation_euler", {1: (0, 0, 0), 24: (0, 0.2, 1)})
        keyed(kid, "scale", {1: (1, 1, 1), 24: (1.5, 1, 1)})
        for owner, space in ((kid, "WORLD"), *([(square, "LOCAL")] if not at else [])):
            held_by(owner, first, owner_space=space, use_transform_limit=True, **kinds[first]).name = f"first {at}"
            for kind in others:
                held_by(owner, kind, owner_space=space, **kinds[kind])


@scene()
def limits_that_play():
    """Bug, fixed 2026-12-29: a limit whose bound, or what puts that in force, keys or a driver play came
    baked, and gone at home, as did what a driver read of one."""
    lead = control(open={1: 0.2, 24: 0.8}, on={1: 1, 9: 0, 17: 1})
    keyed(lead, "location", {1: (0, 0, 0), 12: (0.4, 0, 0.3), 24: (0.1, 0, 0.6)})
    post = boned(link("Post", bpy.data.armatures.new("Post")), low=((0, 0, 0), (0, 0, 1), None), high=((0, 0, 1), (0.3, 0.2, 1.8), "low"), freed=((1, 0, 0), (1, 0, 1), None))["low"].id_data
    for owner in post.pose.bones:
        owner.rotation_mode = "XYZ"
        keyed(owner, "rotation_euler", {1: (0, 0, 0), 24: (0.9, 0, 0.5)})
    walks, turns = {1: (0, 0, 0), 24: (1, 0.5, 0.7)}, {1: (0, 0, 0), 24: (0.2, 0.1, 1.2)}
    rows = {
        "Keyed": ("LIMIT_LOCATION", dict(use_max_x=True, use_min_z=True), dict(max_x={1: 0.1, 10: 0.7, 24: 0.4}, min_z={1: 0.3, 24: 0.1}), {}),
        "Driven": ("LIMIT_LOCATION", dict(use_max_x=True, use_max_y=True, max_y=0.3), {}, dict(max_x=("v * 0.5 + 0.1", '["open"]'), use_max_y=("v", '["on"]'))),
        "Led": ("LIMIT_LOCATION", dict(use_max_z=True), {}, dict(max_z=("v", "location.z"))),
        "Turned": ("LIMIT_ROTATION", dict(use_limit_z=True, min_z=-0.2), dict(max_z={1: 0.1, 24: 0.8}), {}),
        "Eased": ("LIMIT_ROTATION", dict(max_z=0.4, min_z=-0.1), {}, dict(use_limit_z=("v", '["on"]'))),
        "Sized": ("LIMIT_SCALE", dict(use_max_x=True), dict(max_x={1: 1.0, 24: 1.4}), {}),
        "low": ("LIMIT_ROTATION", dict(use_limit_x=True), {}, dict(max_x=("v * 0.5", '["open"]'))),
        "high": ("LIMIT_ROTATION", dict(use_limit_x=True), dict(max_x={1: 0.0, 24: 0.4}), {}),
        "freed": ("LIMIT_ROTATION", dict(min_x=-0.1, max_x=0.3), dict(use_limit_x={1: 1, 12: 0, 18: 1}), {}),
        "Still": ("LIMIT_LOCATION", dict(use_max_x=True, max_x=0.6), {}, {}),
    }
    for at, (name, (kind, settings, keys, reads)) in enumerate(rows.items()):
        kid = post.pose.bones.get(name) or sheet(name, 2, 0.3)
        con = held_by(kid, kind, owner_space="LOCAL" if kid.id_data == post else "WORLD", use_transform_limit=True, **settings)
        if kid.id_data != post:
            for path, values in (("location", walks), ("rotation_euler", turns), ("scale", {1: (1, 1, 1), 24: (1.8, 1, 1)})):
                keyed(kid, path, values)
        for setting, values in keys.items():
            keyed(con, setting, values)
        for setting, (expression, path) in reads.items():
            driven(con, setting, expression, v=(lead, path))
        read = next(iter((*keys, *(setting for setting in reads if setting != "use_limit_z"), *settings)))
        driven(link(f"Reads {name}", location=(3, at, 0)), "location", "v * 2 + 0.1", 0, v=(kid.id_data, f"{con.path_from_id()}.{read}"))


@scene()
def influences_that_are_read():
    """Bug, fixed 2026-12-29: a driver that read a constraint's influence came baked, and at home the
    constraint it read of was gone: another's that is one minus it, or any number made of one. One that
    reads another of its own node's is Maya's to play (``ma_numbers_read``): Blender plays that a frame late."""
    lead = control(sw={1: 0.0, 24: 1.0})
    keyed(lead, "location", {1: (0, 0, 0), 12: (2, 0, 1), 24: (3, 1, 2)})
    goal = sheet("Goal", 2, 0.2, location=(2, 2, 3))
    keyed(goal, "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 1)})
    keyed(goal, "scale", {1: (1, 1, 1), 24: (2, 2, 2)})
    post = boned(link("Post", bpy.data.armatures.new("Post")), low=((0, 0, 0), (0, 0, 1), None), high=((0, 1, 0), (0.3, 1.2, 0.8), None))["low"].id_data
    rises, own, reads = {1: 0.0, 24: 1.0}, "v * 0.5 + 0.2", (lead, '["sw"]')
    rows = {  # whose: its constraints, each (what it is, its settings, what its influence is by: a number, keys, or a driver)
        "Keyed": [("COPY_LOCATION", dict(target=lead), rises)],
        "Still": [("COPY_LOCATION", dict(target=lead), 0.4)],
        "Driven": [("COPY_LOCATION", dict(target=lead), (own, *reads))],
        "Other": [("COPY_LOCATION", dict(target=goal), ("1 - v", "Keyed", 0))],
        "Turned": [("COPY_ROTATION", dict(target=goal), rises)],
        "Placed": [("COPY_LOCATION", dict(target=lead), {1: 1.0, 24: 0.3}), ("COPY_LOCATION", dict(target=goal), 0.4)],
        "Child": [("CHILD_OF", dict(target=lead), rises)],
        "Aimed": [("DAMPED_TRACK", dict(target=lead), {1: 0.2, 24: 1.0})],
        "Sized": [("COPY_SCALE", dict(target=goal), (own, *reads))],
        "Bound": [("LIMIT_LOCATION", dict(use_max_z=True, max_z=0.1, owner_space="WORLD"), rises)],
        "Idle": [("COPY_LOCATION", dict(), rises)],
        "low": [("COPY_LOCATION", dict(target=lead), rises)],
        "high": [("COPY_ROTATION", dict(target=goal), ("1 - v", "low", 0))],
    }
    made = {}
    for at, (name, cons) in enumerate(rows.items()):
        kid = post.pose.bones.get(name) or sheet(name, 2, 0.3, location=(0, at, 0.5))
        for order, (kind, settings, by) in enumerate(cons):
            con = made[name, order] = held_by(kid, kind, **settings)
            if isinstance(by, dict):
                keyed(con, "influence", by)
            elif isinstance(by, float):
                con.influence = by
            elif by[1] is lead:
                driven(con, "influence", by[0], v=by[1:])
            else:
                driven(con, "influence", by[0], v=(made[by[1:]].id_data, f"{made[by[1:]].path_from_id()}.influence"))
            if name not in ("Other", "high"):
                driven(link(f"Reads {name} {order}", location=(5, at, order)), "location", "v * 2", 0, v=(kid.id_data, f"{con.path_from_id()}.influence"))


@scene()
def settings_that_play():
    """Bug, fixed 2026-12-29: a constraint Maya has not came baked, and gone at home, where a setting
    of it keys or a driver play, or a driver reads: a distance, a bound, a number of a map, an offset."""
    lead = control(sw={1: 0.0, 24: 1.0}, on={1: 1, 9: 0, 17: 1})
    keyed(lead, "location", {1: (0, 0, 0), 12: (2, 0, 1), 24: (3, 1, 2)})
    keyed(lead, "scale", {1: (1, 1, 1), 24: (1.6, 1.2, 1)})
    post = boned(link("Post", bpy.data.armatures.new("Post")), low=((0, 0, 0), (0, 0, 1.5), None), high=((0, 1, 0), (0.3, 1.2, 0.8), None))["low"].id_data
    keyed(post.pose.bones["low"], "location", {1: (0, 0, 0), 24: (1, 2, 0.5)})
    switch, away, map_of = (lead, '["on"]'), dict(target=lead, limit_mode="LIMITDIST_INSIDE"), dict(target=lead, map_from="LOCATION", from_max_x=3.0)
    rows = {  # whose: the kind of constraint, its settings, those keys play, those a driver of the lead's plays, and one that is read
        "Near": ("LIMIT_DISTANCE", away, dict(distance={1: 0.5, 24: 1.5}), {}, "distance"),
        "Far": ("LIMIT_DISTANCE", {**away, "limit_mode": "LIMITDIST_OUTSIDE"}, {}, dict(distance="1 + v * 2"), "distance"),
        "Still": ("LIMIT_DISTANCE", dict(target=lead, distance=1.2, limit_mode="LIMITDIST_ONSURFACE"), {}, {}, "distance"),
        "Off": ("LIMIT_DISTANCE", dict(target=lead, mute=True), dict(distance={1: 1.5, 24: 0.5}), {}, "distance"),
        "low": ("LIMIT_DISTANCE", away, dict(distance={1: 0.5, 24: 1.5}), {}, "distance"),
        "high": ("LIMIT_DISTANCE", away, {}, dict(distance="v + 0.5"), "distance"),
        "Bound": ("LIMIT_LOCATION", dict(use_max_z=True, min_x=0.3, owner_space="WORLD"), dict(max_z={1: 0.2, 24: 1.5}), dict(use_min_x=switch), "max_z"),
        "Turned": ("LIMIT_ROTATION", dict(use_limit_z=True, owner_space="WORLD"), dict(max_z={1: 0.6, 24: 1.2}), dict(min_z="v * 0.4 - 0.2"), "max_z"),
        "Sized": ("LIMIT_SCALE", dict(use_max_x=True, owner_space="WORLD"), dict(max_x={1: 1.0, 24: 1.5}), {}, "max_x"),
        "Floored": ("FLOOR", dict(target=lead, floor_location="FLOOR_Z"), dict(offset={1: 0.0, 24: 0.8}), {}, "offset"),
        "Mapped": ("TRANSFORM", dict(map_of, map_to="LOCATION", to_max_z=0.5, mix_mode="ADD"), dict(to_max_x={1: 0.5, 24: 2.0}), dict(from_max_x="2 + v"), "to_max_x"),
        "Turns": ("TRANSFORM", dict(map_of, map_to="ROTATION"), dict(to_max_z_rot={1: 0.5, 24: 2.0}), {}, "to_max_z_rot"),
        "Raised": ("COPY_SCALE", dict(target=lead), dict(power={1: 0.5, 24: 1.5}), {}, "power"),
        "Kept": ("MAINTAIN_VOLUME", {}, dict(volume={1: 1.0, 24: 2.0}), {}, "volume"),
        "Stretched": ("STRETCH_TO", dict(target=lead), dict(rest_length={1: 1.0, 24: 2.0}), dict(bulge="1 - v"), "rest_length"),
        "Along": ("COPY_LOCATION", dict(target=post, subtarget="low"), dict(head_tail={1: 0.0, 24: 1.0}), {}, "head_tail"),
        "Watches": ("DAMPED_TRACK", dict(target=post, subtarget="low"), {}, dict(head_tail="v"), "head_tail"),
        "Hinged": ("PIVOT", dict(target=lead, rotation_range="ALWAYS_ACTIVE"), dict(offset={1: (0, 0, 0), 24: (0.5, 0, 1)}), {}, ""),
    }
    above = link("Above", location=(0.2, 0, 0.3), rotation_euler=(0.2, 0.3, 0), scale=(1.2, 1.2, 1.2))
    for at, (name, (kind, settings, keys, drivers, read)) in enumerate(rows.items()):
        kid = post.pose.bones.get(name) or sheet(name, 2, 0.3, parent=above if settings.get("owner_space") else None)
        if kid.id_data != post:
            keyed(kid, "location", {1: (0, at, 0), 10: (1.5, at, 0.4), 24: (0.5, at, 2)})
            keyed(kid, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.2, 1.4)})
            keyed(kid, "scale", {1: (1, 1, 1), 24: (1.8, 1.2, 1)})
        con = held_by(kid, kind, **settings)
        for setting, values in keys.items():
            keyed(con, setting, values)
        for setting, by in drivers.items():
            driven(con, setting, "v" if by is switch else by, v=by if by is switch else (lead, '["sw"]'))
        if read:
            driven(link(f"Reads {name}", location=(6, at, 0)), "location", "v * 2", 0, v=(kid.id_data, f"{con.path_from_id()}.{read}"))


@scene()
def average_sizes():
    """Bug, fixed 2026-12-29: a driver that reads an *Average Scale*, in any of its spaces, came baked."""
    sizes, turns = {1: (1, 1, 1), 12: (2, 0.5, 1.4), 24: (0.7, 1.2, 1.6)}, {1: (0, 0, 0), 24: (0.5, 0.7, 0.2)}
    above = link("Above", rotation_euler=(0.3, 0.4, 0.5))
    keyed(above, "scale", {1: (1, 1, 1), 24: (1, 2, 0.5)})  # what hangs under it leans
    post = boned(link("Post", bpy.data.armatures.new("Post")), low=((0, 0, 0), (0, 0, 1), None), high=((0, 0, 1), (0.3, 0.2, 1.8), "low"))["low"].id_data
    owners = [(sheet("Alone", 2, 0.3, location=(1, 0, 0)), ""), (sheet("Leans", 2, 0.3, parent=above), ""), (sheet("Mirrored", 2, 0.3, location=(2, 0, 0)), ""), (post, "low"), (post, "high")]
    for at, (obj, bone) in enumerate(owners):
        held = obj.pose.bones[bone] if bone else obj
        held.rotation_mode = "XYZ"
        keyed(held, "scale", {frame: (-x if held.name == "Mirrored" else x, y, z) for frame, (x, y, z) in sizes.items()})
        keyed(held, "rotation_euler", turns)
        for on, space in enumerate(("WORLD_SPACE", "LOCAL_SPACE", "TRANSFORM_SPACE")):
            reads = link(f"{bone or obj.name} {space[:5].lower()}", location=(4 + on, at, 0))
            curve = reads.driver_add("location", 2)
            curve.driver.expression, var = "s * 0.5 + 0.1", curve.driver.variables.new()
            var.name, var.type = "s", "TRANSFORMS"
            var.targets[0].id, var.targets[0].bone_target, var.targets[0].transform_type, var.targets[0].transform_space = obj, bone, "SCALE_AVG", space


@scene(near=CHORDS)
def numbers_that_are_read():
    """Bug, fixed 2026-12-29: how far along its curve a Follow Path runs and the pole angle of an IK, read
    by a driver, were said twice, as the number and as a property: what a hand gave one in Maya, what
    read it had none of."""
    lead = control(sw={1: 0.0, 24: 1.0})
    curve = way("Way", ((0, 0, 0), (2, 1, 1), (4, 0, 0)))
    cons = {name: runs(sheet(name, 2, 0.3), curve, shares) for name, shares in (("Keyed", {1: 0.0, 24: 0.9}), ("Driven", {}), ("Still", {}))}
    cons["Still"].offset_factor = 0.4
    driven(cons["Driven"], "offset_factor", "v * 0.5 + 0.2", v=(lead, '["sw"]'))
    pole = sheet("Pole", 2, 0.1, location=(6, -2, 1))
    leg = boned(link("Leg", bpy.data.armatures.new("Leg"), location=(6, 0, 0)), thigh=((0, 0, 2), (0, 0.1, 1), None), shin=((0, 0.1, 1), (0, 0, 0), "thigh"), foot=((0, 0, 0), (0, 0.4, 0), None))
    keyed(leg["foot"], "location", {1: (0, 0, 0), 12: (0, 0.3, 0.5), 24: (0, 0.1, 0.8)})
    cons["shin"] = held_by(leg["shin"], "IK", target=leg["foot"].id_data, subtarget="foot", chain_count=2, pole_target=pole, pole_angle=-1.57)
    keyed(cons["shin"], "pole_angle", {1: -1.57, 24: -0.8})
    for at, (name, con) in enumerate(cons.items()):
        setting = "pole_angle" if name == "shin" else "offset_factor"
        driven(link(f"Reads {name}", location=(0, 3 + at, 0)), "location", "v * 2", 0, v=(con.id_data, f"{con.path_from_id()}.{setting}"))


@scene()
def rides_short_of_a_bone():
    """Bug, fixed 2026-12-28: an *Armature* constraint one of whose targets names no bone, which Blender
    turns off whole, came home less that target, its others too where it named an armature alone."""
    rig = boned(link("Post", bpy.data.armatures.new("Post")), low=((0, 0, 0), (0, 0, 1), None), high=((0, 0, 1), (0.3, 0.2, 1.8), "low"))
    high = rig["high"]
    high.rotation_mode = "XYZ"
    keyed(high, "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0, 0.3)})
    post, prop = high.id_data, sheet("Prop", 2, 0.1, location=(3, 0, 0))
    rows = ([(post, "high"), (None, "")], [(post, ""), (post, "low")], [(None, "")], [], [(prop, ""), (post, "high")], [(post, "gone"), (post, "low")], [(post, "low"), (post, "high")])
    for owner, held in [*((sheet(f"Kid{at}", 2, 0.3, location=(0.5, at, 1)), held) for at, held in enumerate(rows)), (rig["low"], rows[1])]:
        con = owner.constraints.new("ARMATURE")
        for at, (target, bone) in enumerate(held):
            made = con.targets.new()
            made.target, made.subtarget, made.weight = target, bone, (0.75, 0.25)[at]


@scene()
def painted_by_an_input_s_name():
    """Bug, fixed 2026-12-28: a driver of a material's number whose path names the input
    (``inputs["Metallic"]``), as a person types it, was baked: Blender itself tells it by its place.
    2026-12-29: so was one of a material Maya spells otherwise (``Dot.ted``): sought by Maya's name."""
    lead = sheet("Lead", 2, 0.2)
    lead["shine"] = 0.0
    keyed(lead, '["shine"]', {1: 0.0, 24: 1.0})
    for name, word in (("Named", '"Metallic"'), ("Placed", "1"), ("Dot.ted", "1")):
        material = paint(name, (0.2, 0.5, 0.8))
        sheet(f"{name}Kid", 2, 0.3).data.materials.append(material)
        driven(material.node_tree, f'nodes["Principled BSDF"].inputs[{word}].default_value', "a * 0.5", a=(lead, '["shine"]'))


@scene()
def local_beneath_a_turned_parent():
    """Bug, fixed 2026-12-27: what hangs with Ctrl+P under a turned parent and has a constraint in
    Local Space Maya has none of came home with its channels told anew from the parent, which such a
    constraint counts from: baked, or its numbers another's."""
    top, lead = sheet("Top", 2, 0.5, location=(1, 0, 1)), sheet("Lead", 2, 0.2)
    keyed(top, "rotation_euler", {1: (0.5, 0.3, 0.9), 24: (0.2, 0.3, 1.6)})
    keyed(lead, "location", {1: (0, 0, 0), 24: (0.6, 0.3, 0.2)})
    keyed(lead, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.2, 1.4)})
    own = {"owner_space": "LOCAL"}
    bpy.context.scene.frame_set(1)
    for at, (kind, settings) in enumerate(
        (
            ("COPY_LOCATION", {"target": lead, "use_offset": True, "use_y": False, "target_space": "LOCAL"}),
            ("COPY_ROTATION", {"target": lead, "mix_mode": "ADD", "use_x": False, "target_space": "LOCAL"}),
            ("COPY_TRANSFORMS", {"target": lead, "mix_mode": "AFTER_FULL", "target_space": "LOCAL"}),
            ("LIMIT_ROTATION", {"use_limit_z": True, "max_z": 0.8}),
        )
    ):
        kid = sheet(f"Kid{at}", 2, 0.3, location=(1.4, 0.5 + at, 1.2), rotation_euler=(0, 0, 0.3))
        keyed(kid, "rotation_euler", {1: (0, 0, 0.3), 24: (0, 0, 1.4)})
        kid.parent = top
        kid.matrix_parent_inverse = top.matrix_world.inverted()
        held_by(kid, kind, **own, **settings)


#: What leaves a thing with no size: along one axis, two of them, and all three.
FLATS = ((0, 1, 1), (1, 1, 0), (1, 0, 0), (0, 0, 0))


@scene()
def sized_to_nothing():
    """Bug, fixed 2026-12-30: what hangs under an object with a size of 0 was told from it by the inverse of a
    frame that has none: it stood in Maya, and at home, sized and sheared by 5e15."""
    for row, over in enumerate(((2, 0.5, 1.5), (-1, 1, 1))):
        for at, size in enumerate(FLATS):
            top = link(f"Top{row}{at}", location=(8 * at, 10 * row, 0), rotation_euler=(0.2, 0.3, 0.5), scale=over)
            flat = sheet(f"Flat{row}{at}", 2, location=(1, 2, 3), rotation_euler=(0.5, -0.3, 0.9), scale=size, parent=top)
            kid = sheet(f"Kid{row}{at}", 2, location=(3, 1, 2), rotation_euler=(0.4, 0.7, 1.1), scale=(1.5, 0.75, 1.25), parent=flat)
            keyed(kid, "location", {1: (3, 1, 2), 24: (6, 1, 2)})
            keyed(kid, "rotation_euler", {1: (0.4, 0.7, 1.1), 24: (2.5, 0.7, 1.1)})
            sheet(f"Under{row}{at}", 2, location=(0, 2, 0), rotation_euler=(0.2, 0, 0), parent=kid)


@scene(frames=(1, 4, 6, 9, 12, 14, 18, 24))
def sized_through_nothing():
    """Bugs, fixed 2026-12-30: what hangs under an object keyed through a size of 0 came home keyed on every frame, by 1e12
    on that one; and one keyed past it along two axes, which is a half turn too, came home turned so."""
    for row, keys in enumerate(({1: 1, 12: 0, 24: 1}, {1: 1, 12: 0, 24: -1}, {1: 1, 6: 0, 14: 0, 24: 1})):
        for at, axes in enumerate(((0,), (1, 2), (0, 1, 2))):
            held = link(f"Held{row}{at}", location=(8 * at, 10 * row, 0), rotation_euler=(0.5, -0.3, 0.9))
            keyed(held, "scale", {frame: [size if axis in axes else one for axis, one in enumerate((1.2, 0.8, 1.1))] for frame, size in keys.items()})
            kid = sheet(f"Kid{row}{at}", 2, location=(3, 1, 2), rotation_euler=(0.4, 0.7, 1.1), scale=(1.5, 0.75, 1.25), parent=held)
            keyed(kid, "rotation_euler", {1: (0.4, 0.7, 1.1), 24: (0.4, -1, 1.1)})
            sheet(f"Under{row}{at}", 2, location=(0, 2, 0), rotation_euler=(0.2, 0, 0), parent=kid)


@scene()
def bones_sized_to_nothing():
    """Bug, fixed 2026-12-30: what hangs on a bone sized 0 or on one under it was told by the inverse of its flat pose."""
    for at, (size, how) in enumerate((*((size, "FULL") for size in FLATS), (FLATS[-1], "NONE"))):
        posed = boned(link(f"Rig{at}", bpy.data.armatures.new(f"Rig{at}"), location=(6 * at, 0, 0), rotation_euler=(0.2, 0.3, 0.5)), low=((0, 0, 0), (0, 2, 0.5), None), mid=((0, 2.5, 0.5), (1, 4, 1), "low"), high=((1, 4, 1), (1, 6, 1), "mid"))
        posed["mid"].bone.inherit_scale, posed["low"].scale, posed["mid"].rotation_mode = how, size, "XYZ"
        keyed(posed["mid"], "rotation_euler", {1: (0, 0.2, 0.5), 24: (0, 0.2, -1)})
        for bone in ("low", "high"):
            kid = sheet(f"Kid{at}{bone}", 2, location=(1, 0, 0), rotation_euler=(0, 0.3, 0), parent=posed["low"].id_data)
            kid.parent_type, kid.parent_bone = "BONE", bone


@scene()
def driven_to_nothing():
    """Bug, fixed 2026-12-30: under a size a driver gives, 0 from frame 12 on, what a constraint holds came home turned
    by a frame of none, or keyed; a skin there has points at home, of a size Blender has the inverse of."""
    dial = sheet("Dial", 2, location=(-5, 0, 0))
    keyed(dial, "location", {1: (-5, 0, 1), 12: (-5, 0, 0), 24: (-5, 0, 0)})
    goal = sheet("Goal", 2, location=(0, 8, 3), rotation_euler=(0.3, 0.4, 0.6))
    keyed(goal, "location", {1: (0, 8, 3), 24: (0, 8, 6)})
    top = link("Top", location=(2, 8, 0), rotation_euler=(0.5, -0.3, 0.9))
    held_by(sheet("Kid", 2, location=(3, 1, 2), rotation_euler=(0.4, 0.7, 1.1), scale=(1.5, 0.75, 1.25), parent=top), "COPY_LOCATION", target=goal)
    hero, body = rig("Hero", parent=top), sheet("Body", size=2.0, location=(0, 0, 1), rotation_euler=(1.5, 0, 0))
    body.parent = hero
    bind(body, hero)
    posed = boned(link("Rig", bpy.data.armatures.new("Rig")), low=((0, 0, 0), (0, 2, 0.5), None), mid=((0, 2.5, 0.5), (1, 4, 1), "low"))
    rides = sheet("Rides", 2, location=(1, 0, 0), rotation_euler=(0, 0.3, 0), parent=posed.id_data)
    rides.parent_type, rides.parent_bone = "BONE", "mid"
    for owner in (top, posed["low"]):
        for axis in range(3):
            driven(owner, "scale", "z * 1.5", axis, z=(dial, "location.z"))


@scene(frames=(1, 6, 11, 12, 14, 18, 24))
def shown_in_turn():
    """Bug, fixed 2026-12-31: rigs that show in turn, each sized to nothing while another shows, so one has no size at
    whatever frame the scene is measured at. A skin of such a one was left out, and one with no skin lost the whole file:
    each is bound where it first has a size, and one that never has one as if it had."""
    first, then = {1: 1, 11: 1, 12: 0, 24: 0}, {1: 0, 11: 0, 12: 1, 24: 1}
    for at, (name, sizes) in enumerate((("First", first), ("Then", then), ("Itself", then), ("Beside", then), ("Bare", then), ("Never", None), ("NeverBare", None))):
        top = link(name, location=(4 * at, 2, 0), rotation_euler=(0.5, -0.3, 0.9))
        hero = rig(f"{name}_Rig", parent=top)
        if name.endswith("Bare"):
            keyed(hero.pose.bones["a"], "location", {1: (0.1, 0.2, 0), 24: (0, 0, 0.3)})
        else:
            bind(sheet(f"{name}_Body", size=2.0, location=(0, 0, 1), rotation_euler=(1.5, 0, 0), parent=top if name == "Beside" else hero), hero)
        keyed(top, "location", {1: (4 * at, 2, 0), 24: (4 * at, 2, 3)})
        if sizes:
            keyed(hero if name == "Itself" else top, "scale", {frame: (size,) * 3 for frame, size in sizes.items()})
        else:
            top.scale = 0, 0, 0


@scene(frames=(1, 4, 6, 9, 12, 14, 18, 24))
def limits_over_nothing():
    """Bug, fixed 2026-12-30: a size keyed 2, 0, 2 under a *Limit Scale* played its least in Maya at 0, which Blender
    leaves as it is. One whose least is keyed holds no size of 0 where the file stands, but later."""
    for at, limits in enumerate((dict(min=0.5, max=1.5), dict(min=0.5), dict(max=1.5))):
        for row, space in enumerate(("WORLD", "LOCAL")):
            top = link(f"Top{row}{at}", location=(1, 2, 3), rotation_euler=(0.2, 0.7, 0.2), scale=(1.5, 0.7, 1)) if space == "LOCAL" else None
            held = sheet(f"Held{row}{at}", 2, location=(8 * at, 8 * row, 0), rotation_euler=(0.4, 0.5, 0.7), parent=top)
            sizes = {1: 2, 6: 0, 14: 0, 24: 2} if row else {1: 2, 12: 0, 24: 2}
            keyed(held, "scale", {frame: (size, 1, 1) if at else (size,) * 3 for frame, size in sizes.items()})
            words = {f"{word}_{x}": value for word, value in limits.items() for x in "xyz"}
            held_by(held, "LIMIT_SCALE", owner_space=space, **words, **{f"use_{word}": True for word in words})
            sheet(f"Kid{row}{at}", 2, location=(3, 1, 2), rotation_euler=(0.4, 0.7, 1.1), scale=(1.5, 0.75, 1.25), parent=held)
    later = sheet("Later", 2, location=(24, 0, 0), rotation_euler=(0.4, 0.5, 0.7))
    keyed(later, "scale", {1: (2, 1, 1), 12: (0, 1, 1), 24: (2, 1, 1)})
    keyed(held_by(later, "LIMIT_SCALE", use_min_x=True), "min_x", {1: -0.5, 9: 0.6, 24: 0.9})


@scene(frames=(1, 2, 4, 6, 7, 8, 10, 13, 15, 17, 20, 22, 24))
def handles_past_their_span():
    """Bug, fixed 2026-12-30: Blender plays two handles longer than the span they share shortened, so that time never
    turns back, and they went to Maya as they are set, which plays them so: 0.17 of a meter off."""
    for at, kind in enumerate(("FREE", "ALIGNED")):
        made = sheet(kind.title(), 2, location=(0, 4 * at, 0))
        for path, by in (("location", 1.0), ("rotation_euler", 0.5), ("scale", 0.3)):
            keyed(made, path, {frame: (1.0 + by * value, 4 * at + value, 1.0) for frame, value in ((1, 0.0), (5, 2.0), (7, 2.1), (14, -1.0), (18, -1.0), (24, 3.0))})
        for curve in AnimUtils.get_fcurves([made]):
            for index, point in enumerate(curve.keyframe_points):
                point.handle_left_type = point.handle_right_type = kind
                point.handle_left = (point.co.x - (1.5 + index % 3 if kind == "FREE" else 2), point.co.y + (0.4 if kind == "FREE" else -0.5))
                point.handle_right = (point.co.x + (1 + 3 * (index % 2) + (8 if index == 3 else 0) if kind == "FREE" else 3), point.co.y + 0.7)
            curve.update()


@scene()
def held_in_nothing():
    """Bug, fixed 2026-12-30: an object a constraint holds under one with a size of 0 went to Maya by the inverse of
    that one's frame. What no live form of Maya's says is told by its keys (``test_ma_stating.py``)."""
    kinds = {"COPY_ROTATION": ((0, 2), {}), "TRACK_TO": ((0, 1, 2), dict(track_axis="TRACK_X", up_axis="UP_Z")), "COPY_LOCATION": (range(4), {})}
    for row, (kind, (live, settings)) in enumerate(kinds.items()):
        for at, size in ((at, FLATS[at]) for at in live):
            goal = sheet(f"Goal{row}{at}", 2, location=(8 * at, 8 * row, 3), rotation_euler=(0.3, 0.4, 0.6))
            keyed(goal, "location", {1: (8 * at, 8 * row, 3), 24: (8 * at, 8 * row, 6)})
            flat = link(f"Flat{row}{at}", location=(8 * at + 2, 8 * row, 0), rotation_euler=(0.5, -0.3, 0.9), scale=size)
            held_by(sheet(f"Kid{row}{at}", 2, location=(3, 1, 2), rotation_euler=(0.4, 0.7, 1.1), scale=(1.5, 0.75, 1.25), parent=flat), kind, target=goal, **settings)


@scene(moved={'lead["k.R"]': 0.3, 'Named["k R"]': -0.2})
def named_as_maya_names_none():
    """Bug, fixed 2026-12-30: an influence driven by a property whose name Maya has none like (a dot in it, a space)
    read a new one at home that held nothing, and was baked with all that hung on it."""
    lead, arm = link("lead", location=(1, 2, 3), rotation_euler=(0.3, 0.4, 0.5)), link("Named", bpy.data.armatures.new("Named"))
    lead["k.R"] = arm["k.L"] = arm["k R"] = 0.5  # before a driver reads one: Blender takes that for dead else
    bones = boned(arm, **{f"b{at}": ((at, 0, 0), (at, 0, 1), None) for at in range(4)})
    unkeyed(arm)
    bones["b0"]["s.l"] = 0.5
    for at, (holder, path) in enumerate(((lead, '["k.R"]'), (arm, '["k.L"]'), (arm, '["k R"]'), (arm, 'pose.bones["b0"]["s.l"]'))):
        for owner in (bones[f"b{at}"], sheet(f"held{at}", 2, 0.4, location=(at, 3, 0))):
            driven(held_by(owner, "COPY_ROTATION" if at % 2 else "COPY_LOCATION", target=lead), "influence", "k", k=(holder, path))


@scene(moved={"wrist": (0.1, 0.1, 0.15), "tip": (-0.1, 0.05, 0.2)}, near=CHORDS)
def solved_over_each_other():
    """Two IKs that share a bone (the whole table of how they may: ``test_shared_ik_trip.py``): the upper chain is
    solved first, the other from the pose that leaves."""
    at = [Vector(place) for place in ((0, 0, 1.6), (0.35, -0.1, 1.6), (0.7, 0, 1.62), (1.0, -0.08, 1.6))]
    bones = unkeyed(boned(link("Arm", bpy.data.armatures.new("Arm")), **{f"arm{n}": (at[n], at[n + 1], f"arm{n - 1}" if n else None) for n in range(3)})["arm0"].id_data).pose.bones
    for name, last, to in (("wrist", 1, (0.6, 0.1, 1.8)), ("tip", 2, (0.8, 0.2, 1.7))):
        goal, pole = link(name, parent=link(f"{name}_way")), link(f"{name}_pole", location=(at[last - 1] + at[last + 1]) / 2 + Vector((0, -1, 0)))
        keyed(goal.parent, "location", {1: tuple(at[last + 1]), 12: to, 24: tuple(at[last + 1] * 0.9)})
        held_by(bones[f"arm{last}"], "IK", target=goal, pole_target=pole, pole_angle=math.pi / 2, chain_count=2, iterations=500)


@scene()
def turned_in_each_order():
    """A thing and a bone turned about all three axes in each order there is, the next by it, in its own order."""
    orders = ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")
    bones = boned(link("Orders", bpy.data.armatures.new("Orders")), **{name: ((0.3 * at, 0, 0), (0.3 * at, 0, 0.3), None) for at, name in enumerate(orders)})
    for at, name in enumerate(orders):
        thing = sheet(f"thing_{name}", 1, 0.2, location=(0.3 * at, 1, 0), rotation_mode=name)
        bones[name].rotation_mode = orders[at - 1]
        keyed(thing, "rotation_euler", {1: (0.2, -0.3, 0.1), 12: (1.1, 0.6, -0.8), 24: (-0.4, 1.2, 2.0)})
        held_by(bones[name], "COPY_ROTATION", target=thing, target_space="LOCAL", owner_space="LOCAL", euler_order=name)


@scene(moved={"lead": (0.2, 0.1, 0.3)})
def drivers_by_kind():
    """Each kind a driver is, and each kind of thing one reads, by two nodes that turn and are sized as they go."""
    ways = [link(f"{name}_way", location=(at, 0, 0.5)) for at, name in enumerate(("lead", "other"))]
    keyed(ways[0], "location", {1: (0, 0, 0), 12: (0.4, 0.3, 0.6), 24: (0.1, -0.2, 0.9)})
    keyed(ways[0], "rotation_euler", {1: (0, 0, 0), 24: (0.5, 0.7, 0.3)})
    keyed(ways[1], "rotation_euler", {1: (0.2, 0, 0), 24: (0.1, -0.4, 0.8)})
    keyed(ways[1], "scale", {1: (1, 1, 1), 24: (1.2, 1.5, 0.7)})
    lead, other = link("lead", parent=ways[0]), link("other", parent=ways[1])
    bpy.context.view_layer.update()

    def reads(name, kind, *variables, expression=""):
        curve = sheet(name, 1, 0.3, location=(0, 1, 0)).driver_add("location", 0)
        curve.driver.type = kind
        for at, (way, *what) in enumerate(variables):
            variable = curve.driver.variables.new()
            variable.name, variable.type = f"v{at}", way
            for target, held in zip(variable.targets, (lead, other)[:: 1 if way != "TRANSFORMS" else -1]):
                target.id = held
            for setting, value in (what[0] if what else {}).items():
                setattr(variable.targets[0], setting, value)
        if expression:
            curve.driver.expression = expression

    place, size = ("TRANSFORMS", {"transform_type": "LOC_Z"}), ("TRANSFORMS", {"transform_type": "SCALE_Y"})
    for kind in ("AVERAGE", "SUM", "MIN", "MAX"):
        reads(kind.lower(), kind, place, ("LOC_DIFF",), size)
    reads("apart", "SCRIPTED", ("ROTATION_DIFF",), expression="v0")
    reads("aside", "SCRIPTED", ("TRANSFORMS", {"transform_type": "LOC_Y"}), expression="v0")
    reads("tall", "SCRIPTED", ("TRANSFORMS", {"transform_type": "SCALE_Z"}), expression="v0 * 0.5")
    for mode, turn in (("AUTO", "ROT_Y"), ("YXZ", "ROT_X"), ("QUATERNION", "ROT_W"), ("QUATERNION", "ROT_Y"), ("SWING_TWIST_X", "ROT_X"), ("SWING_TWIST_Y", "ROT_Y"), ("SWING_TWIST_Z", "ROT_Z")):
        reads(f"{mode.lower()}_{turn[-1].lower()}", "SCRIPTED", ("TRANSFORMS", {"transform_type": turn, "rotation_mode": mode}), expression="v0")
    now = sheet("told", 1, 0.3).driver_add("location", 2).driver
    told = now.variables.new()
    told.name, told.type = "v0", "CONTEXT_PROP"
    told.targets[0].context_property, told.targets[0].data_path = "ACTIVE_SCENE", "frame_current"
    now.expression = "v0 / 24"


@scene(baked=("/Held/clamped", "/Held/acted", "/opened"), moved={"lead": (0.2, 0.1, 0.3)})
def bones_held():
    """A bone by each constraint that mostly holds objects, all by one control and one way; and what no form of
    Maya's plays, an *Action* and a bone's *Clamp To*, keyed."""
    way = link("lead_way")
    keyed(way, "location", {1: (0, 0, 0), 12: (0.5, 0.3, 0.4), 24: (0.2, -0.3, 0.8)})
    keyed(way, "rotation_euler", {1: (0, 0, 0), 24: (0.3, 0.2, 0.9)})
    lead = link("lead", parent=way)
    line = bpy.data.curves.new("road", "CURVE")
    line.dimensions, line.use_path, line.resolution_u = "3D", True, 64
    spline = line.splines.new("BEZIER")
    spline.bezier_points.add(3)
    for point, place in zip(spline.bezier_points, ((0, 0, 0), (0.5, 0.4, 0.2), (1.0, -0.3, 0.5), (1.6, 0, 0.6))):
        point.co, point.handle_left_type, point.handle_right_type = place, "AUTO", "AUTO"
    road = link("road", line, location=(0, 2, 0))
    kinds = ("spun", "floored", "pathed", "pivoted", "filled", "clamped", "acted")
    bones = unkeyed(boned(link("Held", bpy.data.armatures.new("Held")), **{name: ((0.4 * at, 0, 0.2), (0.4 * at, 0, 0.5), None) for at, name in enumerate(kinds)})["spun"].id_data).pose.bones
    for at, name in enumerate(kinds):
        keyed(bones[name], "location", {1: (0, 0, 0), 24: (0.1, 0.2, 0.1 * at)})
        keyed(bones[name], "rotation_euler", {1: (0, 0, 0), 24: (0.2, 0.3, 0.1 * at)})
    held_by(bones["spun"], "TRANSFORM", target=lead, map_from="LOCATION", map_to="ROTATION", from_min_x=0, from_max_x=1, to_min_x_rot=0, to_max_x_rot=1.0, target_space="WORLD", owner_space="LOCAL")
    held_by(bones["floored"], "FLOOR", target=lead, floor_location="FLOOR_Z", offset=0.1)
    path = held_by(bones["pathed"], "FOLLOW_PATH", target=road, use_fixed_location=True, use_curve_follow=True)
    for frame, value in ((1, 0.1), (24, 0.8)):
        path.offset_factor = value
        path.keyframe_insert("offset_factor", frame=frame)
    held_by(bones["pivoted"], "PIVOT", target=lead, rotation_range="ALWAYS_ACTIVE")
    held_by(bones["filled"], "MAINTAIN_VOLUME", free_axis="SAMEVOL_Y", mode="STRICT")
    held_by(bones["clamped"], "CLAMP_TO", target=road, main_axis="CLAMPTO_X")
    opens = sheet("opened", 1, 0.4, location=(0, -1, 0))
    for owner in (opens, bones["acted"]):
        source = link("source") if owner is opens else owner.id_data
        kept = owner.id_data.animation_data.action if owner is not opens else None
        source.animation_data_create().action = bpy.data.actions.new(f"open_{owner.name}")
        path = owner if owner is not opens else source
        keyed(path, "rotation_euler", {1: (0, 0, 0), 11: (0, 1.2, 0)})
        does = source.animation_data.action
        if kept:
            source.animation_data.action = kept
        else:
            source.animation_data_clear()
            bpy.data.objects.remove(source)
        held_by(owner, "ACTION", target=lead, action=does, transform_channel="LOCATION_X", target_space="WORLD", min=0.0, max=0.7, frame_start=1, frame_end=11)


# ------------------------------------------------------------------ whole rigs, whose parts hang on each other
def bones_of(sides, above, **chains):
    """``{name: (head, tail, parent)}`` of a bone for each row of *chains*, ``{name: (head, tail, parent)}``; one of a
    side told as at its left, its twin at the other of *sides* across x."""
    return {
        f"{name}.{side}": tuple((x * at[0], *at[1:]) for at in (head, tail)) + (parent if parent in above else f"{parent}.{side}",)
        for side, x in sides.items() for name, (head, tail, parent) in chains.items()
    }  # fmt: skip


@scene(moved={"Hero:elbow.L": (0.2, 0, 0.3), "Hero:elbow.R": (0, 0.3, -0.3), "Hero:knee.L": (0.4, 0, 0), "Hero:clavicle.R": (0, 0.1, 0.05), "Hero:wag0": (0.1, 0, 0.1), "Dog": (0.3, 0, 0)})
def a_runner():
    """A character whose parts hang on each other: arms that go over from FK to IK by a switch, hands that go over from
    the ground to the chest or the head, legs on feet that roll, a tail laid along a curve its own controls hook, a back
    that bends along its length, a skin with shapes its joints and its breath play, a cage about its belly, a sword handed
    from the back to a hand, a leash to a dog that reads its stride, and lamps, a paint and a hat its controls set."""
    hero = link("Hero", bpy.data.armatures.new("Hero"), location=(0.5, 0.3, 0), rotation_euler=(0, 0, 0.4), scale=(1.1, 1.1, 1.1))
    trunk = dict(
        root=((0, 0, 0), (0, 0.4, 0), None), hips=((0, 0, 1), (0, 0, 1.2), "root"), spine=((0, 0, 1.2), (0, 0.03, 1.5), "hips"), chest=((0, 0.03, 1.5), (0, 0, 1.8), "spine"),
        neck=((0, 0, 1.8), (0, -0.02, 1.95), "chest"), head=((0, -0.02, 1.95), (0, 0, 2.25), "neck"), look=((0, -1.5, 2.1), (0, -1.8, 2.1), "root"),
    )  # fmt: skip
    arm = {"upper": ((0.2, 0, 1.75), (0.55, 0.05, 1.7), "clavicle"), "fore": ((0.55, 0.05, 1.7), (0.95, 0, 1.68), "upper")}
    limbs = dict(clavicle=((0.03, 0, 1.72), (0.2, 0, 1.75), "chest"), **arm)
    for kind in ("fk", "ik"):
        limbs.update({f"{kind}_{name}": (head, tail, above if above == "clavicle" else f"{kind}_{above}") for name, (head, tail, above) in arm.items()})
    limbs.update(
        grip=((0.95, 0, 1.68), (1.1, 0, 1.68), "root"), hand=((0.95, 0, 1.68), (1.1, 0, 1.68), "fore"), elbow=((0.55, 0.7, 1.7), (0.55, 0.9, 1.7), "root"),
        thigh=((0.12, 0, 1), (0.13, -0.04, 0.52), "hips"), shin=((0.13, -0.04, 0.52), (0.13, 0.03, 0.08), "thigh"), foot=((0.13, 0.03, 0.08), (0.13, -0.14, 0.02), "shin"),
        sole=((0.13, 0.03, 0), (0.13, -0.2, 0), "root"), heel=((0.13, 0.08, 0), (0.13, 0, 0), "sole"), ball=((0.13, -0.14, 0.02), (0.13, -0.2, 0.02), "heel"), ankle=((0.13, 0.03, 0.08), (0.13, 0.1, 0.08), "ball"), knee=((0.13, -0.8, 0.52), (0.13, -1, 0.52), "sole"),
        eye=((0.04, -0.08, 2.1), (0.04, -0.16, 2.1), "head"),
    )  # fmt: skip
    tail = {f"tail{at}": ((0, 0.05 + 0.2 * at, 1.05 - 0.05 * at), (0, 0.25 + 0.2 * at, 1.0 - 0.05 * at), f"tail{at - 1}" if at else "hips") for at in range(4)}
    grips = {f"wag{at}": ((0, y, z), (0, y + 0.1, z), "hips") for at, (y, z) in enumerate(((0.05, 1.05), (0.45, 1.0), (0.9, 0.8)))}
    pose = boned(hero, **trunk, **bones_of({"L": 1, "R": -1}, trunk, **limbs), **tail, **grips)
    unkeyed(hero)
    drawn = ("hips", "spine", "chest", "neck", "head", *(f"{name}.{side}" for name in ("clavicle", "upper", "fore", "hand", "thigh", "shin", "foot") for side in "LR"), *tail)
    for bone in hero.data.bones:
        bone.use_deform = bone.name in drawn
    hero.data.bones["spine"].bbone_segments = 4
    dials = {"ik.L": {1: 0.0, 6: 0.0, 12: 1.0, 24: 1.0}, "ik.R": {1: 1.0, 24: 1.0}, "space.L": {1: 0.0, 12: 0.0, 20: 1.0}, "roll": {1: 0.0, 8: 0.6, 16: -0.3, 24: 0.4}, "wet": {1: 0.1, 24: 0.8}}
    for name, keys in dials.items():
        keyed(hero, f'["{name}"]', keys)

    def reads(name):
        return hero, f'["{name}"]'

    for side, x in (("L", 1), ("R", -1)):
        held_by(pose[f"ik_fore.{side}"], "IK", target=hero, subtarget=f"grip.{side}", pole_target=hero, pole_subtarget=f"elbow.{side}", pole_angle=-math.pi / 2, chain_count=2)
        for name in arm:
            held_by(pose[f"{name}.{side}"], "COPY_TRANSFORMS", target=hero, subtarget=f"fk_{name}.{side}")
            driven(held_by(pose[f"{name}.{side}"], "COPY_TRANSFORMS", target=hero, subtarget=f"ik_{name}.{side}"), "influence", "k", k=reads(f"ik.{side}"))
            keyed(pose[f"fk_{name}.{side}"], "rotation_euler", {1: (0, 0, 0), 12: (0.5, 0.1, 0.4 * x), 24: (-0.3, 0.2 * x, 0)})
        driven(held_by(pose[f"hand.{side}"], "COPY_ROTATION", target=hero, subtarget=f"grip.{side}"), "influence", "k", k=reads(f"ik.{side}"))
        keyed(pose[f"grip.{side}"], "location", {1: (0, 0, 0), 12: (-0.2, 0.1, -0.2 * x), 24: (-0.3, 0.3, 0.1)})
        keyed(pose[f"grip.{side}"], "rotation_euler", {1: (0, 0, 0), 24: (0.4, 0.3 * x, 0.2)})
        held_by(pose[f"shin.{side}"], "IK", target=hero, subtarget=f"ankle.{side}", pole_target=hero, pole_subtarget=f"knee.{side}", pole_angle=-math.pi / 2, chain_count=2)
        held_by(pose[f"foot.{side}"], "DAMPED_TRACK", target=hero, subtarget=f"ball.{side}")
        keyed(pose[f"sole.{side}"], "location", {1: (0, 0.2 * x, 0), 7: (0, 0, 0.15 * (x > 0)), 13: (0, -0.2 * x, 0), 19: (0, 0, 0.15 * (x < 0)), 24: (0, 0.2 * x, 0)})
        driven(pose[f"heel.{side}"], "rotation_euler", "max(-r, 0)", 0, r=reads("roll"))
        driven(pose[f"ball.{side}"], "rotation_euler", "max(r, 0)", 0, r=reads("roll"))
        held_by(pose[f"eye.{side}"], "DAMPED_TRACK", target=hero, subtarget="look")
        held_by(pose[f"eye.{side}"], "LIMIT_ROTATION", owner_space="LOCAL", use_limit_x=True, min_x=-0.3, max_x=0.3, use_limit_z=True, min_z=-0.4, max_z=0.4)
    spaces = held_by(pose["grip.L"], "ARMATURE")
    for bone in ("root", "chest", "head"):
        at = spaces.targets.new()
        at.target, at.subtarget = hero, bone
    for at, text in enumerate(("1 - min(s, 1)", "s if s < 1 else 2 - s", "max(s - 1, 0)")):
        curve = hero.driver_add(f'pose.bones["grip.L"].constraints["{spaces.name}"].targets[{at}].weight')
        read = curve.driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path, curve.driver.expression = "s", hero, '["space.L"]', text
    keyed(pose["root"], "location", {1: (0, 0, 0), 24: (0, -0.8, 0)})
    keyed(pose["hips"], "location", {1: (0, -0.04, 0), 7: (0.02, 0, 0), 13: (0, -0.04, 0), 19: (-0.02, 0, 0), 24: (0, -0.04, 0)})
    keyed(pose["hips"], "rotation_euler", {1: (0, 0.2, 0), 13: (0.1, -0.2, 0), 24: (0, 0.2, 0)})
    keyed(pose["chest"], "rotation_euler", {1: (0, -0.2, 0), 13: (0.15, 0.2, 0.05), 24: (0, -0.2, 0)})
    keyed(pose["spine"], "bbone_curveoutx", {1: 0.0, 12: 0.06, 24: -0.03})
    keyed(pose["look"], "location", {1: (0, 0, 0), 12: (0.8, 0, 0.3), 24: (-0.5, 0.2, 0)})
    held_by(pose["head"], "DAMPED_TRACK", target=hero, subtarget="look", track_axis="TRACK_Z", influence=0.5)
    way_of = way("tail_way", ((0, 0.05, 1.05), (0, 0.45, 1.0), (0, 0.9, 0.8)))
    under(way_of, hero)
    way_of.matrix_world = hero.matrix_world
    for at in range(3):
        hooked(way_of, hero, range(3 * at, 3 * at + 3), bone=f"wag{at}")
    held_by(pose["tail3"], "SPLINE_IK", target=way_of, chain_count=4, use_chain_offset=True)
    keyed(pose["wag1"], "location", {1: (0, 0, 0), 8: (0.15, 0, 0.05), 16: (-0.15, 0, 0), 24: (0, 0, 0.1)})
    keyed(pose["wag2"], "location", {1: (0, 0, 0), 8: (-0.2, 0, 0.2), 16: (0.3, 0, 0), 24: (0, 0, 0)})

    skin = sheet("Skin", count=12, size=2.4, location=(0, 0, 1.2), rotation_euler=(math.pi / 2, 0, 0))
    under(skin, hero)
    skin.matrix_world = hero.matrix_world @ skin.matrix_basis
    bind(skin, hero)
    bend_l, bend_r, breath = shaped(skin, "elbow.L", "elbow.R", "breath")
    for key, side in ((bend_l, "L"), (bend_r, "R")):
        driven(key, "value", "min(max(abs(a) * 1.2, 0), 1)", a=(hero, f"fore.{side}", "ROT_X"))
    keyed(breath, "value", {1: 0.0, 9: 1.0, 17: 0.0, 24: 0.6})
    paint_of = paint("Hide", (0.6, 0.4, 0.3))
    skin.data.materials.append(paint_of)
    driven(paint_of.node_tree.nodes["Principled BSDF"].inputs["Roughness"], "default_value", "1 - w", w=reads("wet"))

    pad, sword, hat, lamp = sheet("Pad", 2, 0.3, location=(0.75, 0.3, 2)), sheet("Sword", 3, 0.6, location=(0.2, 0.7, 1.7)), sheet("Hat", 2, 0.4, location=(0.5, 0.3, 2.6)), link("Lamp", bpy.data.lights.new("Lamp", "SPOT"), location=(0.5, 0.2, 2.7))
    for obj, bone in ((pad, "clavicle.L"), (hat, "head"), (lamp, "head")):
        on_bone(obj, hero, bone)
    driven(lamp.data, "energy", "w * 100", w=reads("wet"))
    driven(hat, "hide_viewport", "w > 0.5", w=reads("wet"))
    hero_rest = hero.matrix_world.copy()
    for bone, keys in (("chest", {1: 1.0, 10: 1.0, 11: 0.0}), ("hand.R", {1: 0.0, 10: 0.0, 11: 1.0})):
        con = held_by(sword, "CHILD_OF", target=hero, subtarget=bone)
        con.inverse_matrix = (hero_rest @ hero.data.bones[bone].matrix_local).inverted()
        keyed(con, "influence", keys)
    dog = sheet("Dog", 3, 0.5, location=(1.5, 1, 0.3))
    driven(dog, "location", "1 - y * 0.8", 1, y=(hero, "root", "LOC_Y"))
    driven(dog, "location", "0.3 + abs(z) / 2", 2, z=(hero, "sole.L", "LOC_Z"))
    held_by(dog, "TRACK_TO", target=hero, subtarget="hips", track_axis="TRACK_X", up_axis="UP_Z")
    collar = link("Collar", location=(0.2, 0, 0.1), parent=dog)
    leash = sheet("Leash", 2, 0.4, location=(1.5, 0.3, 1.5))
    held_by(leash, "COPY_LOCATION", target=hero, subtarget="hand.L")
    held_by(leash, "STRETCH_TO", target=collar, rest_length=1.0)


@scene(moved={"Boom:up": (0.3, 0, 0.4), "Boom:spool": (0, 0.2, 0.1), "Boom:out": (0, 0.3, 0), "Shade": (0.2, 0.3, 0), "Wheel0_near": (0, 0.2, 0), "NearHalf": (0.1, 0, 0.1)})
def a_loader():
    """A machine whose parts hang on each other: it runs down a line by a slider its wheels turn by, its cab turns with a
    weight that slides the other way, two IKs hold bones they share, pistons run between those, a hose is laid along a
    curve they hook, a load goes from the ground into the shovel, and a bellows, a shade, a lamp and a far half that is
    the near one mirrored read them."""
    go = control(go={1: 0.0, 12: 0.45, 24: 0.8})
    go.name = "Helm"
    keyed(go, "rotation_euler", {1: (0, 0, 0), 8: (0, 0, 0.5), 24: (0, 0, -0.4)})
    line = way("Line", ((0, 0, 0), (6, 0, 0)), "POLY", location=(0, -3, 0.5), rotation_euler=(0, 0, 0.3))
    body = sheet("Body", 3, 2.0)
    driven(runs(body, line, {}, forward_axis="FORWARD_X", up_axis="UP_Z"), "offset_factor", "g", g=(go, '["go"]'))
    halves = {"near": link("NearHalf", parent=body), "far": link("FarHalf", parent=body, scale=(1, -1, 1))}
    wheel = sheet("Wheel", 3, 0.7).data
    bpy.data.objects.remove(bpy.data.objects["Wheel"])
    for half, over in halves.items():
        for at, x in enumerate((-0.8, 0.8)):
            fork = link(f"Fork{at}_{half}", location=(x, -1, -0.2), parent=over)
            if at:
                held_by(fork, "COPY_ROTATION", target=go, use_x=False, use_y=False, owner_space="LOCAL", target_space="LOCAL", influence=0.6)
            driven(link(f"Wheel{at}_{half}", wheel, parent=fork, rotation_euler=(math.pi / 2, 0, 0)), "rotation_euler", "g * 6 / 0.35", 1, g=(go, '["go"]'))
    cab = sheet("Cab", 2, 1.0, location=(0, 0, 0.5), parent=body)
    keyed(cab, "rotation_euler", {1: (0, 0, 0), 10: (0, 0, 0.9), 24: (0, 0, -0.7)})
    held_by(cab, "LIMIT_ROTATION", owner_space="LOCAL", use_limit_z=True, min_z=-0.6, max_z=0.8, use_transform_limit=True)
    weight = sheet("Weight", 2, 0.4, location=(-0.7, 0, 0.2), parent=cab)
    held_by(
        weight, "TRANSFORM", target=cab, owner_space="LOCAL", target_space="LOCAL", map_from="ROTATION", map_to="LOCATION", map_to_y_from="Z",
        from_min_z_rot=-0.8, from_max_z_rot=0.8, to_min_y=0.3, to_max_y=-0.3,
    )  # fmt: skip

    boom = link("Boom", bpy.data.armatures.new("Boom"), location=(0.3, 0, 0.1), parent=cab)
    pose = boned(
        boom, base=((0, 0, 0), (0, 0, 0.2), None), lift=((0, 0, 0.2), (0.7, -0.05, 0.9), "base"), reach=((0.7, -0.05, 0.9), (1.4, 0, 0.7), "lift"), shovel=((1.4, 0, 0.7), (1.6, 0.05, 0.3), "reach"),
        tool=((1.4, 0, 0.7), (1.4, 0.2, 0.7), "base"), tilt=((1.6, 0.05, 0.3), (1.6, 0.25, 0.3), "tool"), up=((0.7, 0, 1.8), (0.7, 0, 2), "base"), out=((2.4, 0, 1), (2.6, 0, 1), "tool"),
        ram=((0.35, 0.1, 0.15), (0.45, 0.1, 0.35), "base"), rod=((0.6, 0.1, 0.65), (0.5, 0.1, 0.5), "lift"), push=((0.6, 0.12, 1), (0.8, 0.12, 0.95), "lift"), pull=((1.3, 0.12, 0.8), (1.1, 0.12, 0.85), "reach"),
        spool=((-0.2, 0, 0.3), (-0.2, 0, 0.4), "base"), ram_at=((0.35, 0.1, 0.15), (0.35, 0.2, 0.15), "base"), rod_at=((0.6, 0.1, 0.65), (0.6, 0.2, 0.65), "lift"),
        push_at=((0.6, 0.12, 1), (0.6, 0.22, 1), "lift"), pull_at=((1.3, 0.12, 0.8), (1.3, 0.22, 0.8), "reach"),
    )  # fmt: skip
    unkeyed(boom)
    for bone, goal, pole in (("reach", "tool", "up"), ("shovel", "tilt", "out")):
        held_by(pose[bone], "IK", target=boom, subtarget=goal, pole_target=boom, pole_subtarget=pole, pole_angle=-math.pi / 2, chain_count=2 if bone == "reach" else 1)
    keyed(pose["tool"], "location", {1: (0, 0, 0), 9: (-0.4, 0, -0.5), 16: (-0.2, 0.1, 0.3), 24: (0, 0, -0.2)})
    keyed(pose["tilt"], "location", {1: (0, 0, 0), 9: (0.1, 0, 0.1), 24: (-0.1, 0, 0)})
    for one, other, kind in (("ram", "rod", "DAMPED_TRACK"), ("push", "pull", "STRETCH_TO")):
        for owner, target in ((one, other), (other, one)):  # by what stands where the other does: no loop
            held_by(pose[owner], kind, target=boom, subtarget=f"{target}_at")

    hose = way("HoseWay", ((-0.2, 0, 0.3), (0.3, 0.2, 1.4), (1.1, 0.1, 1.2)), parent=boom)
    for rows, bone in ((range(0, 3), "spool"), (range(3, 6), "push"), (range(6, 9), "pull")):
        hooked(hose, boom, rows, bone=bone)
    tube = link("Hose", bpy.data.armatures.new("Hose"), parent=boom)
    points = ((-0.2, 0, 0.3), (0, 0.1, 0.8), (0.3, 0.2, 1.3), (0.7, 0.2, 1.35), (1.05, 0.1, 1.25))
    links = boned(tube, **{f"hose{at}": (points[at], points[at + 1], f"hose{at - 1}" if at else None) for at in range(4)})
    held_by(links["hose3"], "SPLINE_IK", target=hose, chain_count=4, y_scale_mode="FIT_CURVE", xz_scale_mode="NONE")
    skin = sheet("HoseSkin", 6, 1.6, location=(0.4, 0.1, 0.9), rotation_euler=(math.pi / 2, 0, 0), parent=boom)
    bind(skin, tube)

    load = sheet("Load", 2, 0.4, location=(3, -1.5, 0.2))
    grab = held_by(load, "CHILD_OF", target=boom, subtarget="shovel")
    bpy.context.view_layer.update()
    grab.inverse_matrix = (boom.matrix_world @ boom.data.bones["shovel"].matrix_local).inverted()
    keyed(grab, "influence", {1: 0.0, 9: 0.0, 10: 1.0, 24: 1.0})
    ground = sheet("Ground", 6, 12.0)
    held_by(sheet("Shade", 2, 0.3, location=(0.9, 0.2, 0), parent=cab), "SHRINKWRAP", target=ground)

    bellows, cage = sheet("Bellows", 4, 0.6, location=(-0.4, 0, 0.9), parent=cab), link("Cage", bpy.data.lattices.new("Cage"), location=(-0.4, 0, 0.9), parent=cab)
    cage.data.points_u, cage.data.points_v, cage.data.points_w = 2, 2, 3
    (squeezed,) = shaped(bellows, "squeezed")
    curve = squeezed.driver_add("value")
    read = curve.driver.variables.new()
    read.name, read.type, curve.driver.expression = "run", "LOC_DIFF", "min(max(2 - run * 3, 0), 1)"
    for target, bone in zip(read.targets, ("ram", "rod")):
        target.id, target.bone_target = boom, bone
    bellows.modifiers.new("Cage", "LATTICE").object = cage
    keyed(cage, "scale", {1: (1, 1, 1), 12: (1, 1, 0.6), 24: (1.2, 1, 1)})
    lamp = link("Beacon", bpy.data.lights.new("Beacon", "POINT"), location=(0, 0, 0.6), parent=cab)
    driven(lamp.data, "energy", "50 + 50 * abs(z)", z=(cab, "rotation_euler[2]"))


@scene()
def out_of_sight():
    """What is hidden by each switch Blender has for it, alone and where another plays, by itself and by its collection;
    an Empty drawn in each way."""
    for at, switches in enumerate((("hide_viewport",), ("hide_render",), ("hide_viewport", "hide_render"), ())):
        hidden = sheet(f"by{at}", location=(at, 0, 0))
        for switch in switches:
            setattr(hidden, switch, True)
        if not switches:
            hidden.hide_set(True)
    for at, (plays, stands) in enumerate((("hide_viewport", "hide_render"), ("hide_render", "hide_viewport"))):
        for still in (False, True):
            blink = sheet(f"blink{at}{int(still)}", location=(at, 2 + still, 0))
            setattr(blink, stands, still)
            keyed(blink, plays, {1: False, 12: True, 24: False})
    for at, name in enumerate(("left_out", "switched_off", "unrendered")):
        shelf = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(shelf)
        held = sheet(f"in_{name}", location=(at, 5, 0))
        bpy.context.scene.collection.objects.unlink(held)
        shelf.objects.link(held)
        layer = bpy.context.view_layer.layer_collection.children[name]
        layer.exclude, shelf.hide_viewport, shelf.hide_render = at == 0, at == 1, at == 2
    for at, kind in enumerate(("PLAIN_AXES", "ARROWS", "SINGLE_ARROW", "CIRCLE", "CUBE", "SPHERE", "CONE")):
        link(f"drawn{at}", location=(at, 7, 0), empty_display_type=kind, empty_display_size=0.2 + 0.1 * at)


@scene()
def keyed_on_one_axis():
    """Bug, fixed 2026-12-30: a knee that rests rolled about its length, turned by an IK whose influence plays, keyed as it
    rests on one axis alone, came home with keys on all three."""
    leg = link("Leg", bpy.data.armatures.new("Leg"))
    boned(leg, up=((0, 0, 2), (0, -0.2, 1), None), lo=((0, -0.2, 1), (0, 0, 0), "up"), goal=((0, 0.2, 0), (0, 0.2, 0.3), None), knee=((0, -1, 1), (0, -1.3, 1), None))
    bpy.ops.object.mode_set(mode="EDIT")
    for bone in ("up", "lo"):
        leg.data.edit_bones[bone].roll = 0.6
    bpy.ops.object.mode_set(mode="OBJECT")
    bones = unkeyed(leg).pose.bones
    keyed(bones["goal"], "location", {1: (0, 0, 0), 12: (0.3, 0.6, 0.4), 24: (-0.2, 0.3, 0.2)})
    solve = held_by(bones["lo"], "IK", target=leg, subtarget="goal", pole_target=leg, pole_subtarget="knee", pole_angle=-math.pi / 2 - 0.6, chain_count=2)
    keyed(solve, "influence", {1: 0.0, 12: 1.0, 24: 0.3})
    for bone, axis, turns in (("up", 2, (0.0, 0.3, 0.7)), ("lo", 0, (0.0, 0.0, 0.0))):
        for frame, turn in zip((1, 12, 24), turns):
            bones[bone].rotation_euler[axis] = turn
            bones[bone].keyframe_insert("rotation_euler", index=axis, frame=frame)


@scene()
def painted_by_other_shaders():
    """A material of each shader Blender has and Maya has not."""
    for at, kind in enumerate(("Toon", "Glass", "Translucent", "Velvet", "Sheen", "Refraction", "Metallic", "Diffuse")):
        if not hasattr(bpy.types, f"ShaderNodeBsdf{kind}"):
            continue
        material = bpy.data.materials.new(kind)
        tree = MatUtils.get_node_tree(material, create=True)
        surface = tree.nodes.new(f"ShaderNodeBsdf{kind}")
        surface.inputs[0].default_value = (0.2, 0.1 * at, 0.8, 1.0)
        tree.links.new(surface.outputs[0], next(node for node in tree.nodes if node.type == "OUTPUT_MATERIAL").inputs["Surface"])
        tree.nodes.remove(tree.nodes["Principled BSDF"])
        sheet(f"worn{at}", location=(at, 0, 0)).data.materials.append(material)


tmp = tempfile.mkdtemp(prefix="btk_blender_scenes_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.node_utils.properties import Properties
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor
    from marks import Marks
    from rig_words import RigWords

    marks = set()  # what a file is given for the way home
    baked, inner = [], ptk.RigTransfer.apply.__func__

    def heard(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        # What stays: a file one record of which was not built is stated again, with what that one was
        # to play sampled (``ToldMotion``), and the rig applied to it anew.
        baked[:] = (said or {}).get("baked") or []
        return said

    ptk.RigTransfer.apply = classmethod(heard)
    words, section, graph = set(), RigGraphExtractor.section, ptk.MaReading.graph

    def extracted(self, *args, **kwargs):
        """What the rig of the open scene says, its words kept (:class:`RigWords`)."""
        said = section(self, *args, **kwargs)
        words.update(RigWords.of(ptk.RigGraph.from_dict((said or {}).get("graph") or {}).records))
        return said

    def read(self, *args, **kwargs):
        """And that of the file it went as."""
        said = graph(self, *args, **kwargs)
        words.update(RigWords.of(ptk.RigGraph.from_dict(said).records))
        return said

    RigGraphExtractor.section, ptk.MaReading.graph = extracted, read

    def together(cases):
        """The scene of *cases*, each made as if alone and all it made named under it (``<case>__<name>``; one
        alone keeps its own names), and ``{a case: what holds it}``, its :func:`scene`'s, by those names."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        view = bpy.context.scene
        view.frame_start, view.frame_end, view.render.fps = 1, 24, 24
        held = {}
        for case in cases:
            before, space = set(bpy.data.user_map()), f"{case}__" if len(cases) > 1 else ""
            SCENES[case][0]()
            for block in [block for block in bpy.data.user_map() if space and block not in before and not block.is_property_readonly("name")]:
                block.name = space + block.name
            view.frame_set(1)
            keys, meshes, frames, idle, free, near, sampled, given_up, moved = SCENES[case][1:]
            named = [["/" * name.startswith("/") + space + name.lstrip("/") for name in names] for names in (keys, meshes, idle, free, sampled, given_up)]
            held[case] = dict(zip(("keys", "meshes", "idle", "free", "sampled", "given_up"), named), frames=frames, near=near, moved={space + who: by for who, by in moved.items()})
        return held

    def sorted_out(said, cases):
        """What each of *cases* has of *said*, told by the names in its keys (of a list, in it): ``{a case: its part}``;
        what names none is the ``""`` one's."""
        out = {case: type(said)() for case in ("", *cases)}
        names = re.compile("|".join(f"(?<![A-Za-z0-9_]){case}(?=__)" for case in cases))
        for key in said:
            words = key[1] if isinstance(key, tuple) else str(key)
            found = names.search(words) if len(cases) > 1 else None
            of = out[cases[0] if len(cases) == 1 else found[0] if found else ""]
            if isinstance(said, dict):
                of[key] = said[key]
            else:
                of.append(key)
        return out

    def set_to():
        """What each object and bone is set to, no constraint and no key counted."""
        out = {}
        for obj in bpy.context.scene.objects:
            for owner in (obj, *(obj.pose.bones if obj.type == "ARMATURE" else ())):
                turn = owner.rotation_quaternion if owner.rotation_mode == "QUATERNION" else owner.rotation_euler
                out[f"{obj.name}:{owner.name}"] = np.round((*owner.location, *turn, *owner.scale), 5).tolist()
        return out

    def played(held):
        """``{(frame, what): numbers}`` at the frames of each case *held*: where each object and bone stands, each
        point is drawn, and what each property a person gave one holds; where each bone rests."""
        rigs = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
        out, go = {(0, f"{obj.name}:{bone.name} rest"): np.array(bone.matrix_local) for obj in rigs for bone in obj.data.bones}, CoreUtils.frame_player()
        cast = sorted_out([obj.name for obj in bpy.context.scene.objects], list(held))
        for frame in sorted({frame for case in held.values() for frame in case["frames"]}):
            go(int(frame), frame % 1.0)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in [bpy.context.scene.objects[name] for case, names in cast.items() if case and frame in held[case]["frames"] for name in names]:
                seen, bones = obj.evaluated_get(graph), obj.pose.bones if obj.type == "ARMATURE" else ()
                if obj.hide_viewport or not seen.is_evaluated:  # Blender works nothing out of what it does not show, by itself or by its collection
                    out[frame, f"{obj.name} hidden"] = np.ones(1)
                    continue
                out[frame, obj.name] = np.array(seen.matrix_world)
                out.update({(frame, f"{obj.name}:{bone.name}"): np.array(seen.matrix_world @ bone.matrix) for bone in seen.pose.bones} if bones else {})
                if obj.type == "CURVE":
                    points = np.array([point.co for point in seen.to_mesh().vertices], "f8").reshape(-1, 3)
                    world = np.array(seen.matrix_world)
                    out[frame, f"{obj.name} points"] = points @ world[:3, :3].T + world[:3, 3]
                    seen.to_mesh_clear()
                if obj.type == "MESH":
                    points = np.empty(3 * len(seen.data.vertices), "f8")
                    seen.data.vertices.foreach_get("co", points)
                    world = np.array(seen.matrix_world)
                    out[frame, f"{obj.name} points"] = points.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
                    if np.linalg.norm(world[:3, :3], axis=0).min() > 1e-6:  # of one with no size Blender bends no skin, so its shade is another's
                        shade = np.empty(3 * len(seen.data.loops), "f8")
                        seen.data.corner_normals.foreach_get("vector", shade)
                        out[frame, f"{obj.name} normals"] = shade.reshape(-1, 3)
                for owner in (obj, *bones):
                    for name in NodeUtils.given_properties(owner.keys()):
                        if not isinstance(owner[name], str):  # a text plays nothing: compared as it is made
                            out[frame, f"{obj.name}:{owner.name}[{name}]"] = np.atleast_1d(owner[name]).astype("f8")
        return out

    def by_hand(held):
        """As :func:`played`, at the middle of what each case is looked at, by the turn of each control of its
        *moved* that a hand has moved then, one of each case at a time, and puts back."""
        out = {}
        for turn, row in enumerate(itertools.zip_longest(*(of["moved"].items() for of in held.values()))):
            hands = []
            for who, by in filter(None, row):
                name, _mark, own = who.partition('["')
                name, _mark, bone = name.partition(":")
                owner = bpy.data.objects[name].pose.bones[bone] if bone else bpy.data.objects[name]
                hands.append((owner, own[:-2] or "location", by if own else Vector(by)))
            for way in (1, -1):
                for owner, what, by in hands:
                    if what == "location":
                        owner.location += way * by
                    else:
                        owner[what] += way * by
                    owner.id_data.update_tag()
                if way == 1:
                    seen = played({case: {**of, "frames": of["frames"][len(of["frames"]) // 2 :][:1]} for case, of in held.items() if turn < len(of["moved"])})
                    out.update({((turn, frame), name): at for (frame, name), at in seen.items() if frame})
        return out

    def lengths():
        """How long each bone of the scene is."""
        return {f"{obj.name}:{bone.name}": bone.length for obj in bpy.context.scene.objects if obj.type == "ARMATURE" for bone in obj.data.bones}

    def shears_of_nothing(path):
        """The curves of the file *path* that shear a node by less than a thousandth."""
        with open(path, encoding="utf-8") as file:
            curves = re.findall(r'createNode animCurve\w+ -n "([^"]*_shear[^"]*)".*?"\.ktv\[[^"]*"\s(.*?);', file.read(), re.S)
        return [name for name, keys in curves if np.ptp(np.array(keys.split()[1::2], "f8")) < 1e-3]

    def made():
        """What the scene is made of: each object's kind and parent, each bone's, each
        constraint's kind and name, each property's kind (a text's words) and what is said of it, and what its data is called; how many keys each channel holds; which groups
        of points are locked, which rig is at rest, which bones are joined to the one above; how many
        drivers and keys each material that plays has."""
        out = {}

        def counted(obj, curve):  # its keys, those that go past its property's ends as Blender holds them there
            ends = Properties.slides(obj, curve.data_path)
            return len(curve.keyframe_points) if ends is None else len(AnimUtils.get_key_curves([curve])[0].within(*ends).keys)

        told_of = lambda *owners: tuple(sorted((name, owner[name] if isinstance(owner[name], str) else type(owner[name]).__name__, getattr(owner[name], "typecode", ""), str(Properties.about(owner, name))) for owner in owners for name in NodeUtils.given_properties(owner.keys())))  # noqa: E731
        worn = {slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
        for block in {*worn, *bpy.context.scene.collection.children_recursive, *(obj.data for obj in bpy.context.scene.objects if obj.data and obj.type != "ARMATURE")}:
            given = {name: block[name] for name in NodeUtils.given_properties(block.keys()) if isinstance(block[name], (str, int, float))}
            if given:
                shown = [round(getattr(block, name, 0.0), 3) for name in ("energy", "spot_size", "spot_blend", "size")]
                out[f"{block.bl_rna.name} {CoreUtils.strip_dup_suffix(block.name)} given"] = given, told_of(block), shown
        for material in worn:
            tree = material.node_tree
            if tree.animation_data:
                out[f"{material.name} sets"] = len(tree.animation_data.drivers), sorted(len(curve.keyframe_points) for curve in AnimUtils.get_fcurves([tree]))
        layers = [bpy.context.view_layer.layer_collection]
        for layer in layers:
            layers += layer.children
            switches = layer.exclude, layer.hide_viewport, layer.collection.hide_viewport, layer.collection.hide_render
            if any(switches):
                out[f"{CoreUtils.strip_dup_suffix(layer.name)} hides"] = switches, sorted(obj.name for obj in layer.collection.objects)
        for obj in bpy.context.scene.objects:
            bones = obj.pose.bones if obj.type == "ARMATURE" else ()
            for owner in (obj, *bones):
                over = getattr(owner.parent, "name", "")
                kinds = told_of(owner, *([obj.data] if owner is obj and bones else ()))  # one node of Maya's is both: what its data was given is the object's there
                takes = () if owner is obj else (owner.bone.inherit_scale, owner.bone.use_inherit_rotation, owner.bone.use_local_location)
                out[f"{obj.name}:{owner.name}"] = obj.type, over, owner.rotation_mode, tuple((con.type, con.name, getattr(con, "use_transform_limit", False), *ridden(con)) for con in owner.constraints), kinds, *takes
            plays = {curve.data_path for curve in (*AnimUtils.get_fcurves([obj]), *(obj.animation_data.drivers if obj.animation_data else ()))}
            out[f"{obj.name} seen"] = obj.hide_get(), *(None if switch in plays else getattr(obj, switch) for switch in ("hide_viewport", "hide_render")), obj.type == "EMPTY" and (obj.empty_display_type, round(obj.empty_display_size, 4))
            out[f"{obj.name} keys"] = {f"{curve.data_path}[{curve.array_index}]": counted(obj, curve) for curve in AnimUtils.get_fcurves([obj])}
            hooks = [(hook.name, hook.object.name, hook.subtarget, tuple(hook.vertex_indices), round(hook.strength, 5)) for hook in obj.modifiers if hook.type == "HOOK"]
            if hooks:
                out[f"{obj.name} hooks"] = hooks
            out[f"{obj.name} loose"] = sorted(tuple(edge.vertices) for edge in obj.data.edges if edge.is_loose) if obj.type == "MESH" else []
            joined = sorted(bone.name for bone in bones if bone.bone.use_connect)
            bent = {prop.identifier for prop in bpy.types.PoseBone.bl_rna.properties if prop.identifier.startswith("bbone_") and not prop.is_readonly}
            told = lambda holder: {word: np.round(np.atleast_1d(value), 4).tolist() for word in sorted(bent) for value in [getattr(holder, word)]}  # noqa: E731
            ends = lambda bone: [getattr(getattr(bone, f"bbone_custom_handle_{end}"), "name", "") for end in ("start", "end")]  # noqa: E731
            out[f"{obj.name} bends"] = [(bone.name, bone.bone.bbone_segments, *ends(bone.bone), told(bone), told(bone.bone)) for bone in bones if bone.bone.bbone_segments > 1]
            out[f"{obj.name} set"] = CoreUtils.strip_dup_suffix(getattr(obj.data, "name", "")), getattr(obj.data, "pose_position", ""), obj.parent_type, sorted(group.name for group in obj.vertex_groups if group.lock_weight), joined
        return out

    def pressed():
        """Each shape key of each mesh: the key it is relative to, its slider's ends, if it is
        muted or locked, the group it is held back by, and what sets it: keys, or a driver by what that
        reads and what its curve makes of a number (a bone's axes are played, not told of)."""
        out = {}
        faces = {obj: obj.data.shape_keys for obj in bpy.context.scene.objects if getattr(obj.data, "shape_keys", None)}
        for obj, keys in faces.items():
            data = keys.animation_data
            curves = {curve.data_path: curve for curve in (*AnimUtils.get_fcurves(keys), *(data.drivers if data else ()))}
            for key in keys.key_blocks:
                curve, by = curves.get(key.path_from_id("value")), "still"
                if getattr(curve, "driver", None):
                    reads = [(target.id, target.data_path or f'pose.bones["{target.bone_target}"].') for variable in curve.driver.variables for target in variable.targets]
                    reads = {(next((face.name for face, held in faces.items() if held == source), source.name), path.partition("].")[0]) for source, path in reads}
                    gives = [value if not curve.keyframe_points else curve.evaluate(value) for value in (-1.0, 0.0, 0.2, 0.5, 0.9, 1.0, 2.0)]
                    by = sorted(reads), [round(min(max(value, key.slider_min), key.slider_max), 3) + 0.0 for value in gives]
                out[f"{obj.name}:{key.name}"] = key.relative_key.name, round(key.slider_min, 4), round(key.slider_max, 4), key.mute, key.lock_shape, key.vertex_group, "keys" if curve and by == "still" else by
        return out

    def painted_so():
        """``{an object: {the color, roughness and opacity its drawn faces wear}, each face's of a mesh}``, at frame 1."""
        bpy.context.scene.frame_set(1)
        out, graph = {}, bpy.context.evaluated_depsgraph_get()

        def of(material):
            if material is None:
                return None
            shader = next(node for node in material.node_tree.nodes if node.type.startswith("BSDF_"))
            if shader.type != "BSDF_PRINCIPLED":
                return shader.type, *(round(value, 3) for value in next(held for held in shader.inputs if "Color" in held.name).default_value[:3])
            surface = shader.inputs
            return tuple(round(value, 3) for value in (*surface["Base Color"].default_value[:3], surface["Roughness"].default_value, surface["Alpha"].default_value))

        for obj in bpy.context.scene.objects:
            if obj.type in ("MESH", "FONT", "CURVE", "META"):
                drawn = obj.evaluated_get(graph).to_mesh()
                worn = [of(material) for material in drawn.materials] or [None]
                faces = [worn[min(face.material_index, len(worn) - 1)] for face in drawn.polygons]
                out[obj.name] = faces if obj.type == "MESH" and not obj.modifiers else sorted(set(faces), key=str)
        return out

    def filed(text, was):
        """``{(frame, a bone): its head's place, and its sizes in order}``, and ``{(frame, a mesh's
        points): where each stands}``: of *was*, and of a file as Maya's own math stands and
        bends them, which no landing has a part in."""
        values, want, has = ptk.MaEval(text), {}, {}

        def over(node):  # what it hangs under, whatever over that
            above = [text.nodes[uid] for uid in node.parents[:1]]
            return [*above, *(held for one in above for held in over(one))]

        joints = [(node, [held.name for held in over(node)]) for node in text.nodes.values() if node.type == "joint"]
        for frame in sorted({at for at, _what in was}):
            values.go(float(frame))
            for node, names in joints:
                key = next(((frame, f"{name}:{node.name}") for name in names if (frame, f"{name}:{node.name}") in was), None)
                if key is not None:
                    held, there = np.reshape(values.world(node), (4, 4)), was[key]
                    has[key] = np.array((held[3, 0], -held[3, 2], held[3, 1], *sorted(np.linalg.norm(held[:3, :3], axis=1)))) / 100
                    want[key] = np.array((*there[:3, 3], *sorted(np.linalg.norm(there[:3, :3], axis=0))))
            for shape in [node for node in text.nodes.values() if node.type == "mesh" and node.parents and not values.get(node, "intermediateObject")]:
                key, points = (frame, f"{text.nodes[shape.parents[0]].name} points"), ptk.MaDeforms.points(values, shape)
                if key in was and points is not None and len(points) == len(was[key]):
                    held = np.reshape(values.world(text.nodes[shape.parents[0]]), (4, 4))
                    has[key], want[key] = (points @ held[:3, :3] + held[3, :3])[:, (0, 2, 1)] * (0.01, -0.01, 0.01), was[key]
        return want, has

    def apart(was, now, near=1e-4):
        """The worst of what stands elsewhere, or is not there."""
        off = {}
        for (frame, name), want in was.items():
            has = now.get((frame, name))
            by = float("inf") if has is None or has.shape != want.shape else float(np.abs(has - want).max()) if want.size else 0.0
            if not by < near * (NORMAL if name.endswith(" normals") else 1):
                off[name] = max(off.get(name, 0.0), round(by, 5))
        return off

    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else list(SCENES)  # some alone
    held = together(asked)
    here_are = kinds()
    truth, parts, looks, shapes, long, moved = played(held), made(), painted_so(), pressed(), lengths(), by_hand(held)  # the hand last: it leaves another frame
    parts.update({f"{key}:{key}": ("MESH", *parts[f"{key}:{key}"][1:]) for of in held.values() for key in of["meshes"]})
    for channels, count in (("idle", None), ("sampled", 24)):
        for name, _dot, channel in (path.partition(".") for of in held.values() for path in of[channels]):
            keys = {path: many for path, many in parts[f"{name} keys"].items() if count or not path.startswith(channel)}
            parts[f"{name} keys"] = {**keys, channel: count} if count else keys
    loose = {f"{path[0]}:{path[-1]}" for of in held.values() for path in (key.strip("/").split("/") for key in (*of["keys"], *of["given_up"]))}  # its constraint became keys
    loose |= {f"{key.partition(':')[0]} keys" for key in loose}
    by_keys = {":".join(key.strip("/").split("/")) for of in held.values() for key in of["keys"]}  # which go with no hand
    moved = {(at, name): seen for (at, name), seen in moved.items() if name.partition(" ")[0] not in by_keys}
    free = {name for of in held.values() for name in of["free"]}
    whole, here = asked[0] if len(asked) == 1 else "whole", truth
    dead = [f"{case}: {who}" for case, of in held.items() for turn, who in enumerate(of["moved"]) if not any(at[0] == turn and "[" not in name and apart({(at[1], name): truth[at[1], name]}, {(at[1], name): seen}) for (at, name), seen in moved.items())]
    check(f"{whole}: each move of a hand moves something here", not dead, dead)
    bpy.context.scene.frame_set(1)

    def each(lap, what, said):
        """A check of each case that *what* holds: nothing of what is *said* against it is its own; and that
        all of that is some case's."""
        for case, own in sorted_out(said, asked).items():
            if case or own:
                check(f"{case or whole}, lap {lap}: {what}", not own, own)

    for lap in (1, 2):
        path, stood = os.path.join(tmp, f"{whole}{lap}.ma"), set_to()
        del baked[:]
        bridge, told = MayaBridge(), []
        bridge.logger.warning = lambda text, *_more, told=told: told.append(str(text))
        bridge.write_transfer(path, params={"RIG_MODE": "rig"})
        silent = [channel for of in held.values() for channel in of["idle"] if any("play nothing" in line and channel in line for line in told) != (lap == 1)]
        each(lap, "what is keyed and plays nothing is said, once", silent)
        unnamed = [key for of in held.values() for key in of["given_up"] if any(f" on {key}{end}" in line and "lands as keys" in line for line in told for end in ",.") != (lap == 1)]
        each(lap, "what Maya's form was found not to play is named, once", unnamed)
        left = set_to()
        each(lap, "the save leaves the scene as it was", {key: (was, left.get(key)) for key, was in stood.items() if left.get(key) != was})
        each(lap, "and playing as it did", apart(here, played(held)))
        each(lap, "no IK reads a joint it turns, which Maya plays otherwise in parallel", list(map(str, ptk.MaIk.loops(ptk.MaText.load(path)))))
        each(lap, "no joint is keyed by the little Blender's own rest and IK leave", shears_of_nothing(path))
        expected = {key for of in held.values() for key in of["keys"]} if lap == 1 else set()
        each(lap, "what arrives keyed is what no form of Maya's plays", sorted(expected ^ set(baked)))
        reading = ptk.MaReading(path)
        values, drew = ptk.MaEval(reading.text), [node for node in reading.text.nodes.values() if node.type == "mesh"]
        text = ptk.MaText.load(path)
        marks.update(re.findall(r'^\taddAttr [^\n]*-ln "(\w+)"', Path(path).read_text(encoding="cp1252", errors="replace"), re.M))
        into = Counter((wire.target[-1], text.canon(text.nodes[wire.target[-1]], wire.into)) for wire in text.wires if "-na" not in wire.words)
        each(lap, "no plug of its file is wired twice, of which Maya makes the first", [f"{text.nodes[uid].name}.{plug}" for (uid, plug), count in into.items() if count > 1])
        want, has = (sorted_out({key: at for key, at in said.items() if key[1] not in free}, asked) for said in filed(text, truth))
        off = {key: by for case, of in held.items() for key, by in apart(want[case], has[case], of["near"]).items()}
        each(lap, "its file plays each bone where it stood, as large, and each skin as it bent", off)
        unused = {shape.name: len(mesh.points) for shape in drew for mesh in [ptk.MaMesh.of(values, shape)] if mesh and len({point for face in mesh.faces for point in face}) != len(mesh.points)}
        each(lap, "each point of a mesh in its file is one of a face", unused)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        del baked[:]
        MayaSceneImport().import_scene(path)
        each(lap, "home, no part of its rig is taken as keys", sorted(set(baked)))
        here, home = played(held), made()
        each(lap, "home, all of it plays as it did", apart(truth, here, 2e-4))
        each(lap, "home, all of it goes with a hand as it did", apart(moved, by_hand(held), 2e-4))
        differ = {key: (said, home.get(key)) for key, said in parts.items() if key not in loose and home.get(key) != said}
        differ.update({key: (parts[key][:3], home.get(key)) for key in loose if ":" in key and home.get(key, ())[:3] != parts[key][:3]})
        differ.update({key: (None, home[key]) for key in home if key not in parts})
        told = {key: tuple({at: count for at, count in of.items() if other.get(at) != count} for of, other in (pair, pair[::-1])) if all(isinstance(of, dict) for of in pair) else pair for key, pair in differ.items()}
        each(lap, "home, made of what it was made of", told)
        now = lengths()
        each(lap, "home, each bone as long as it was", {bone: (size, now.get(bone)) for bone, size in long.items() if abs(now.get(bone, 0.0) - size) > 1e-3 * size})
        kept = pressed()
        each(lap, "home, each shape key as it was, played by what played it", {key: (shapes.get(key), kept.get(key)) for key in {**shapes, **kept} if shapes.get(key) != kept.get(key)})
        seen = painted_so()
        unlike = {key: (worn[:6], seen.get(key, [])[:6]) for key, worn in looks.items() if set(seen.get(key, ())) != set(worn) or len(seen[key]) == len(worn) and seen[key] != worn}
        each(lap, "home, each face wears what it wore", unlike)
        bpy.context.scene.frame_set(13, subframe=0.5)  # the next is sent from amid its keys: a file says the same from any frame
    if "--" not in sys.argv:
        unsaid = [word for word in RigWords.BLENDER if word not in words]
        check("each word of a rig that Maya's scenes have not is said by one of these", not unsaid, unsaid)
        lacks = {what: [kind for kind in every if kind not in (have | set(ELSEWHERE))] for what, (every, have) in here_are.items()}
        check("each kind of constraint, driver, turn and parent Blender has is in one of these", not any(lacks.values()), lacks)
        unmet = Marks.unmet("a Maya node", marks)
        check("each mark a Maya node is given is given by one of these", not unmet, unmet)
        needless = [kind for kind in ELSEWHERE if any(kind in have for _every, have in here_are.values())]
        check("and none is left to another suite that one of these has", not needless, needless)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
