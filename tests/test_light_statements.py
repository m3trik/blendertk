"""blendertk LightStatements headless test: Blender's read and build adapters.

The statement and the factor table are pythontk's and tested there; this holds
what Blender adds: each light type's statement, the sizes Cycles draws (a point
or spot radius whatever the object's scale, an area plate under its world scale,
measured), the scene's unit scale, the working color space, the reports, and the
build that makes an empty or another light the statement's light.

Run: blender --background --factory-startup --python blendertk/tests/test_light_statements.py
"""

import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def near(a, b, tol=1e-5):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(near(x, y, tol) for x, y in zip(a, b))
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(b)))


def same_statement(a, b, tol=1e-5):
    """Equal keys and values, numbers within *tol*."""
    if set(a) != set(b):
        return False
    for key, value in a.items():
        other = b[key]
        if isinstance(value, dict):
            if not isinstance(other, dict) or not same_statement(value, other, tol):
                return False
        elif isinstance(value, (bool, str)) or value is None:
            if value != other:
                return False
        elif not near(value, other, tol):
            return False
    return True


try:
    import bpy
    import pythontk as ptk
    import blendertk as btk

    LS = btk.LightStatements

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def light(name, kind, loc=(0, 0, 0), parent=None):
        obj = bpy.data.objects.new(name, bpy.data.lights.new(name, kind))
        bpy.context.scene.collection.objects.link(obj)
        obj.location = loc
        if parent is not None:
            obj.parent = parent
        return obj

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        if parent is not None:
            obj.parent = parent
        return obj

    def one(obj):
        pairs, notices = LS.read([obj])
        return (pairs[0][1] if pairs else None), notices

    # ------------------------------------------------------------- read: each type
    fresh()
    pt = light("Bulb", "POINT")
    pt.data.energy = 100.0
    pt.data.shadow_soft_size = 0.05
    pt.data.color = (1.0, 0.5, 0.25)
    pt.data.exposure = 1.5
    pt.data.diffuse_factor = 0.75
    pt.data.specular_factor = 0.5
    pt.data.use_shadow = False
    st, notices = one(pt)
    check("a point is a SphereLight", st and st["type"] == "SphereLight", st)
    check("a point's intensity is energy / pi (s = 1, normalize on)", st and near(st["intensity"], 100.0 / math.pi), st)
    check("a point is normalized as Blender's is", st and st["normalize"] is True, st)
    check("a point's radius is meters", st and near(st["radius"], 0.05) and st["treatAsPoint"] is False, st)
    check("color, exposure, diffuse, specular, shadow carry unfolded",
          st and near(st["color"], [1.0, 0.5, 0.25]) and near(st["exposure"], 1.5)
          and near(st["diffuse"], 0.75) and near(st["specular"], 0.5) and st["shadow:enable"] is False, st)
    check("a point has no cone", st and "shaping:cone:angle" not in st, st)
    check("a plain point reads with no notice", notices == [], notices)
    check("the statement validates", st and ptk.LightStatement.validate(st).ok, st)

    pt.data.shadow_soft_size = 0.0
    st, _ = one(pt)
    check("a point of radius 0 is treated as a point", st and st["treatAsPoint"] is True and near(st["radius"], 0.0), st)

    # Cycles draws a point's radius whatever its scale or its parent's (measured).
    fresh()
    rig = empty("Rig")
    rig.scale = (2.0, 2.0, 2.0)
    pt = light("Bulb", "POINT", parent=rig)
    pt.scale = (3.0, 3.0, 3.0)
    pt.data.shadow_soft_size = 0.05
    st, _ = one(pt)
    check("a point's radius ignores its scale and its parent's", st and near(st["radius"], 0.05), st)

    fresh()
    sp = light("Spot", "SPOT")
    sp.data.energy = 50.0
    sp.data.spot_size = math.radians(60.0)
    sp.data.spot_blend = 0.15
    sp.data.shadow_soft_size = 0.1
    st, notices = one(sp)
    check("a spot is a SphereLight shaped by its cone", st and st["type"] == "SphereLight", st)
    check("a spot's cone angle is half its spot size, degrees", st and near(st["shaping:cone:angle"], 30.0), st)
    check("a spot keeps its radius", st and near(st["radius"], 0.1), st)
    check("a spot's blend rides attrs['blender']", st and near(st["attrs"]["blender"]["spot_blend"], 0.15), st)
    check("a spot's soft edge is reported pending", any("Spot" in n and "cone edge" in n for n in notices), notices)
    sp.data.spot_blend = 0.0
    _, notices = one(sp)
    check("a hard spot reads with no notice", notices == [], notices)

    fresh()
    rect = light("Strip", "AREA")
    rect.data.shape = "RECTANGLE"
    rect.data.size = 2.0
    rect.data.size_y = 1.0
    rect.data.energy = 30.0
    rect.data.normalize = False
    rect.scale = (2.0, 3.0, 1.0)
    st, notices = one(rect)
    check("a rectangle is a RectLight", st and st["type"] == "RectLight", st)
    check("a rectangle's sizes are world meters under its scale", st and near(st["width"], 4.0) and near(st["height"], 3.0), st)
    check("a non-normalized area light's intensity is energy / pi", st and near(st["intensity"], 30.0 / math.pi) and st["normalize"] is False, st)
    check("a plain rectangle reads with no notice", notices == [], notices)

    fresh()
    parent = empty("Ceiling")
    parent.scale = (0.5, 0.5, 0.5)
    sq = light("Panel", "AREA", parent=parent)
    sq.data.shape = "SQUARE"
    sq.data.size = 2.0
    st, _ = one(sq)
    check("a square's plate is under its parent's scale too", st and near(st["width"], 1.0) and near(st["height"], 1.0), st)

    fresh()
    disk = light("Disk", "AREA")
    disk.data.shape = "DISK"
    disk.data.size = 1.0
    disk.scale = (2.0, 2.0, 2.0)
    st, _ = one(disk)
    check("a disk is a DiskLight of half its size, world meters", st and st["type"] == "DiskLight" and near(st["radius"], 1.0), st)

    fresh()
    ell = light("Oval", "AREA")
    ell.data.shape = "ELLIPSE"
    ell.data.size, ell.data.size_y = 2.0, 1.0
    pairs, notices = LS.read([ell])
    st = pairs[0][1] if pairs else {}
    check("an ellipse is the rectangle it fits in", (st.get("type"), st.get("width"), st.get("height")) == ("RectLight", 2.0, 1.0), st)
    built, _said = LS.build(empty("Again"), st)
    check("an ellipse is built one again", (built.data.shape, built.data.size, built.data.size_y) == ("ELLIPSE", 2.0, 1.0))
    check("an ellipse is reported by name", any("Oval" in n and "ellipse" in n.lower() for n in notices), notices)

    fresh()
    kept = light("Kept", "POINT")
    flat = light("Flat", "AREA")
    flat.data.shape = "RECTANGLE"
    flat.scale = (0.0, 1.0, 1.0)
    pairs, notices = LS.read([kept, flat])
    check("a plate with no area is not stated, the light beside it is",
          [o.name for o, _ in pairs] == ["Kept"], pairs)
    check("a plate with no area is reported by name",
          any("Flat" in n and "not stated" in n for n in notices), notices)

    fresh()
    sun = light("Sun", "SUN")
    sun.data.energy = 3.0
    sun.data.angle = math.radians(2.0)
    st, _ = one(sun)
    check("a sun is a DistantLight at its strength", st and st["type"] == "DistantLight" and near(st["intensity"], 3.0), st)
    check("a sun's angle is degrees", st and near(st["angle"], 2.0), st)
    sun.data.normalize, sun.data.angle = False, math.radians(40.0)
    for angle in (40.0, 0.0):  # of no angle, Cycles draws it as a normalized one
        sun.data.angle = math.radians(angle)
        st, _ = one(sun)
        check(f"a sun of {angle:g} degrees with normalize off is stated so", st["normalize"] is not bool(angle) and near(st["intensity"], 3.0), st)
        built, _said = LS.build(empty("Again"), st)
        check(f"a sun of {angle:g} degrees with normalize off is built one again", built.data.normalize is False and near(built.data.energy, 3.0), built.data.energy)

    # A point with normalize off states its radiance at a radius; at radius 0
    # Cycles draws what UsdLux does not: stated as the light it is drawn as, and reported.
    fresh()
    off = light("Raw", "POINT")
    off.data.normalize = False
    off.data.shadow_soft_size = 0.0
    off.data.energy = 2.0
    pairs, notices = LS.read([off])
    st = pairs[0][1] if pairs else {}
    check("a point with normalize off at radius 0 is the normalized one of four times its energy",
          st.get("normalize") is True and near(st["intensity"], 8.0 / math.pi), st)
    check("a point with normalize off at radius 0 is reported by name",
          any("Raw" in n and "normalize off" in n for n in notices), notices)
    built, _said = LS.build(empty("Again"), st)
    check("a point with normalize off at radius 0 is built one again",
          built.data.normalize is False and near(built.data.energy, 2.0) and built.data.shadow_soft_size == 0.0)
    off.data.shadow_soft_size = 0.05
    off.data.energy = math.pi
    st, notices = one(off)
    check("a point with normalize off at a radius states energy / pi, unnormalized",
          st and st["normalize"] is False and near(st["intensity"], 1.0) and near(st["radius"], 0.05), st)
    check("a point with normalize off at a radius says nothing pending", not any("pending" in n for n in notices), notices)

    # Kelvin: the controls carry, the table's pending note is said.
    fresh()
    warm = light("Warm", "POINT")
    warm.data.use_temperature = True
    warm.data.temperature = 4500.0
    st, notices = one(warm)
    check("a color temperature carries as kelvin",
          st and st["enableColorTemperature"] is True and near(st["colorTemperature"], 4500.0), st)
    check("a color temperature is measured: nothing pending is said", not any("pending" in n for n in notices), notices)

    # read() with no objects reads every light of the scene, and only lights.
    fresh()
    light("A", "POINT")
    light("B", "SUN")
    empty("NotALight")
    pairs, _ = LS.read()
    check("read() states every light of the scene", sorted(o.name for o, _ in pairs) == ["A", "B"], pairs)

    # ------------------------------------------------------------- read: scene scale
    fresh()
    units = bpy.context.scene.unit_settings
    units.system = "METRIC"
    units.scale_length = 0.01
    pt = light("Bulb", "POINT")
    pt.data.energy = 100.0
    pt.data.shadow_soft_size = 5.0
    area = light("Plate", "AREA")
    area.data.size = 50.0
    st, notices = one(pt)
    check("at scale_length 0.01 a point's intensity is energy x s^2 / pi", st and near(st["intensity"], 100.0 * 1e-4 / math.pi), st)
    check("at scale_length 0.01 a radius of 5 units is 0.05 m", st and near(st["radius"], 0.05), st)
    check("a scene not in meters is measured: nothing pending is said", not any("pending" in n for n in notices), notices)
    st, _ = one(area)
    check("at scale_length 0.01 a 50-unit plate is 0.5 m", st and near(st["width"], 0.5), st)

    # ------------------------------------------------------------- read: color space
    fresh()
    bpy.ops.wm.set_working_color_space(working_space="ACEScg", convert_colors=False)
    red = light("Red", "POINT")
    red.data.color = (1.0, 0.0, 0.0)
    st, notices = one(red)
    check("an ACEScg red reads as linear Rec.709, unclamped",
          st and near(st["color"], [1.7050, -0.1302, -0.0240], 2e-3), st)
    check("a color outside Rec.709 is reported by name", any("Red" in n and "Rec.709" in n for n in notices), notices)

    # ------------------------------------------------------------- build
    def statement(**kw):
        base = {"type": "SphereLight", "intensity": 10.0, "normalize": True}
        base.update(kw)
        return base

    # An empty becomes the light, keeping its name, place, parent, children.
    fresh()
    rig = empty("Rig")
    rig.location = (1.0, 2.0, 3.0)
    node = empty("Key", parent=rig)
    node.location = (0.5, 0.0, 0.0)
    node.rotation_euler = (0.3, 0.2, 0.1)
    node["note"] = "kept"
    child = empty("Child", parent=node)
    child.location = (0.0, 0.0, 1.0)
    extra = bpy.data.collections.new("Extra")
    bpy.context.scene.collection.children.link(extra)
    extra.objects.link(node)
    bpy.context.view_layer.update()
    child_world = child.matrix_world.copy()
    node_world = node.matrix_world.copy()
    built, notices = LS.build(node, statement(radius=0.05))
    bpy.context.view_layer.update()
    check("an empty is built as a light object", built.type == "LIGHT" and built.data.type == "POINT", built.type)
    check("the light keeps the empty's name", built.name == "Key", built.name)
    check("the light keeps the empty's parent", built.parent is rig)
    check("the light stands where the empty stood", near(list(built.matrix_world.col[3]), list(node_world.col[3])))
    check("the light keeps the empty's rotation",
          near([list(r) for r in built.matrix_world.to_3x3()], [list(r) for r in node_world.to_3x3()]))
    check("the light keeps the empty's children", child.parent is built)
    check("a child keeps its world place", near([list(r) for r in child.matrix_world], [list(r) for r in child_world]))
    check("the light keeps the empty's collections",
          {c.name for c in built.users_collection} == {"Scene Collection", "Extra"},
          [c.name for c in built.users_collection])
    check("the light keeps the empty's custom properties", built.get("note") == "kept")
    check("no empty is left behind", "Key" in bpy.data.objects and bpy.data.objects["Key"] is built and len([o for o in bpy.data.objects if o.type == "EMPTY"]) == 2)
    check("a plain build has no notice", notices == [], notices)
    check("energy is intensity x pi (s = 1)", near(built.data.energy, 10.0 * math.pi), built.data.energy)
    check("radius is set in Blender units", near(built.data.shadow_soft_size, 0.05))

    # An importer's light of another type and value is set.
    fresh()
    imp = light("Fill", "POINT")
    imp.data.energy = 3.14159
    imp.data.normalize = False
    imp.scale = (2.0, 4.0, 1.0)
    built, notices = LS.build(imp, {"type": "RectLight", "intensity": 5.0, "normalize": True, "width": 1.0, "height": 0.5})
    check("a light of another type is set", built is imp and built.data.type == "AREA" and built.data.shape == "RECTANGLE", (built.data.type, getattr(built.data, "shape", None)))
    check("its plate holds its world size under its scale", near(built.data.size, 0.5) and near(built.data.size_y, 0.125), (built.data.size, built.data.size_y))
    check("its energy and normalize are the statement's", near(built.data.energy, 5.0 * math.pi) and built.data.normalize is True)

    # A square plate, a disk, a sun, a spot.
    fresh()
    node = empty("Sq")
    built, _ = LS.build(node, {"type": "RectLight", "width": 2.0, "height": 2.0})
    check("an equal-sided RectLight builds a square", built.data.shape == "SQUARE" and near(built.data.size, 2.0))
    node = empty("Dk")
    built, _ = LS.build(node, {"type": "DiskLight", "radius": 0.25})
    check("a DiskLight builds a disk of twice its radius", built.data.shape == "DISK" and near(built.data.size, 0.5))
    node = empty("Sn")
    built, _ = LS.build(node, {"type": "DistantLight", "intensity": 2.0, "normalize": True, "angle": 1.0})
    check("a DistantLight builds a sun", built.data.type == "SUN" and near(built.data.energy, 2.0) and near(math.degrees(built.data.angle), 1.0))
    node = empty("Sp")
    built, notices = LS.build(node, statement(**{"shaping:cone:angle": 20.0, "attrs": {"blender": {"spot_blend": 0.3}}}))
    check("a SphereLight with a cone builds a spot", built.data.type == "SPOT" and near(math.degrees(built.data.spot_size), 40.0, 1e-4))
    check("a spot's blend comes from attrs['blender']", near(built.data.spot_blend, 0.3))
    node = empty("Sp2")
    built, notices = LS.build(node, statement(**{"shaping:cone:angle": 20.0, "shaping:cone:softness": 0.4}))
    check("a soft cone with no Blender blend is reported pending", any("Sp2" in n and "cone edge" in n for n in notices), notices)

    # What Blender cannot build is reported and left as it arrived.
    fresh()
    node = empty("Tube")
    built, notices = LS.build(node, {"type": "CylinderLight", "radius": 0.1, "length": 1.0})
    check("a CylinderLight is not built", built is node and built.type == "EMPTY")
    check("a CylinderLight is reported by name", any("Tube" in n and "CylinderLight" in n for n in notices), notices)
    node = empty("Raw")
    built, notices = LS.build(node, statement(normalize=False, treatAsPoint=True))
    check("a point with normalize off, which lights nothing, is built at no power, and said",
          built.type == "LIGHT" and built.data.energy == 0.0 and any("Raw" in n and "normalize off" in n for n in notices), notices)
    built, notices = LS.build(built, statement(normalize=False, radius=0.05))
    check("a sphere with normalize off is built at energy x pi",
          built.type == "LIGHT" and built.data.normalize is False and near(built.data.energy, 10.0 * math.pi), notices)
    mesh = bpy.data.objects.new("Wall", bpy.data.meshes.new("Wall"))
    bpy.context.scene.collection.objects.link(mesh)
    built, notices = LS.build(mesh, statement())
    check("a mesh is never made a light", built is mesh and built.type == "MESH" and any("Wall" in n for n in notices), notices)

    # Another host's attrs are reported by name.
    fresh()
    node = empty("Key")
    built, notices = LS.build(node, statement(attrs={"maya": {"decay": 2}}))
    check("another host's attrs are reported by name", any("Key" in n and "decay" in n for n in notices), notices)
    check("and ride the light by their own names", built.data.get("decay") == 2, dict(built.data))

    # A setting no key of a statement holds rides attrs['blender'] where it is off Blender's default.
    fresh()
    haze = bpy.data.objects.new("Haze", bpy.data.lights.new("Haze", "POINT"))
    bpy.context.scene.collection.objects.link(haze)
    check("a fresh light has none to say", "attrs" not in LS.read([haze])[0][0][1], LS.read([haze])[0][0][1])
    haze.data.volume_factor = 0.25
    said = LS.read([haze])[0][0][1]
    check("a light's volume share is said", near(said["attrs"]["blender"]["volume_factor"], 0.25), said)
    built, notices = LS.build(empty("Haze2"), said)
    check("and built", near(built.data.volume_factor, 0.25) and not notices, notices)

    # A color below 0 in the working space is reported with the cure.
    fresh()
    node = empty("Red")
    built, notices = LS.build(node, statement(color=[1.7, -0.13, -0.02]))
    check("a color below 0 in the working space is clamped", min(built.data.color) >= 0.0, list(built.data.color))
    check("a color below 0 is reported with the cure",
          any("Red" in n and "ACEScg" in n and "Rec.2020" in n for n in notices), notices)
    bpy.ops.wm.set_working_color_space(working_space="ACEScg", convert_colors=False)
    node = empty("Red2")
    built, notices = LS.build(node, statement(color=[1.7050, -0.1302, -0.0240]))
    check("in ACEScg the same color builds whole", near(list(built.data.color), [1.0, 0.0, 0.0], 2e-3) and notices == [], (list(built.data.color), notices))

    # A shared light datablock is not changed under another object.
    fresh()
    a = light("A", "POINT")
    b = bpy.data.objects.new("B", a.data)
    bpy.context.scene.collection.objects.link(b)
    built, _ = LS.build(b, {"type": "DistantLight", "normalize": True})
    check("a shared light datablock is copied before it is set", a.data.type == "POINT" and built.data.type == "SUN" and a.data is not built.data)

    # An animated empty's motion goes with the light.
    fresh()
    node = empty("Moving")
    node.keyframe_insert("location", frame=1)
    node.location = (0, 0, 5)
    node.keyframe_insert("location", frame=10)
    action = node.animation_data.action
    built, _ = LS.build(node, statement())
    check("an animated empty's action goes with the light", built.animation_data and built.animation_data.action is action)
    bpy.context.scene.frame_set(10)
    check("and it animates the light", near(built.matrix_world.translation.z, 5.0), built.matrix_world.translation.z)

    # ------------------------------------------------------------- round trip
    fresh()
    units = bpy.context.scene.unit_settings
    units.system = "METRIC"
    units.scale_length = 0.01
    made = []
    pt = light("Pt", "POINT")
    pt.data.energy, pt.data.shadow_soft_size, pt.data.color = 80.0, 3.0, (0.2, 0.4, 0.9)
    made.append(pt)
    sp = light("Sp", "SPOT")
    sp.data.spot_size, sp.data.spot_blend, sp.data.exposure = math.radians(50), 0.2, 1.0
    made.append(sp)
    rc = light("Rc", "AREA")
    rc.data.shape, rc.data.size, rc.data.size_y, rc.data.normalize = "RECTANGLE", 40.0, 10.0, False
    rc.scale = (1.5, 2.0, 1.0)
    made.append(rc)
    dk = light("Dk", "AREA")
    dk.data.shape, dk.data.size = "DISK", 20.0
    dk.data.use_temperature, dk.data.temperature = True, 3200.0
    made.append(dk)
    sn = light("Sn", "SUN")
    sn.data.energy, sn.data.angle = 4.0, math.radians(0.5)
    made.append(sn)
    first, _ = LS.read(made)
    for obj, st in first:
        target = empty(obj.name + "_copy")
        target.scale = (3.0, 3.0, 3.0)
        built, notices = LS.build(target, st)
        again, _ = one(built)
        check(f"a {obj.data.type.lower()} read, built and read again states the same light",
              again is not None and same_statement(st, again), (st, again, notices))

    # ------------------------------------------------------------- the bridge's receiver
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    T = ptk.LightTransfer

    def entry(path, light_statement, **kw):
        return T.entry(path, light_statement, **kw)

    # Each node stands where the file has it; the light is built on it.
    fresh()
    grp = empty("grp")
    grp.rotation_euler = (0.0, 0.0, math.radians(90))
    key = empty("asset:key", parent=grp)
    key.location = (0.0, 2.0, 0.0)
    key.rotation_euler = (1.0, 0.5, 0.0)
    key.scale = (4.0, 4.0, 4.0)
    tag = empty("tag", parent=key)
    tag.location = (0.0, 0.0, 1.0)
    fill = empty("fill.001")  # numbered by Blender: the scene held a "fill" already
    hid = empty("hid")
    ghost_light = light("stray", "POINT")
    bpy.context.view_layer.update()
    tag_world = tag.matrix_world.copy()
    key_turn = key.matrix_world.to_3x3().normalized()
    sidecar = {
        "version": ptk.HandoffManifest.VERSION,
        "lights": [
            entry(["grp", "asset:key"], {"type": "RectLight", "intensity": 2.0, "normalize": True,
                                         "width": 1.0, "height": 0.5}),
            entry(["fill"], statement(intensity=4.0)),
            entry(["hid"], statement(), hidden=True),
            entry(["gone"], statement()),
        ],
    }
    imported = [grp, key, tag, fill, hid, ghost_light]
    # What the landing made of each node of the file; the stray light is of none.
    nodes = {"grp": "|grp", "asset:key": "|grp|asset:key", "tag": "|grp|asset:key|tag", "fill.001": "|fill", "hid": "|hid", "stray": "|stray"}
    built, notices = MayaSceneImport.build_lights(sidecar, imported, nodes)
    bpy.context.view_layer.update()
    names = sorted(o.name for o in built)
    check("each statement is built on the node of its path", names == ["asset:key", "fill.001", "hid"], names)
    keyl = bpy.data.objects["asset:key"]
    check("the light is turned as its node was", near([list(r) for r in keyl.matrix_world.to_3x3().normalized()], [list(r) for r in key_turn], 1e-4))
    check("it keeps its place", near(list(keyl.matrix_world.translation), [-2.0, 0.0, 0.0], 1e-4), list(keyl.matrix_world.translation))
    check("it keeps its node's scale, its plate the world size",
          near(list(keyl.matrix_world.to_scale()), [4.0, 4.0, 4.0], 1e-4)
          and near(keyl.data.size * 4.0, 1.0) and near(keyl.data.size_y * 4.0, 0.5), (list(keyl.matrix_world.to_scale()), keyl.data.size))
    check("a child of it stays where it stood",
          near([list(r) for r in tag.matrix_world], [list(r) for r in tag_world], 1e-4))
    check("an object Blender numbered is the node the landing made it of", bpy.data.objects["fill.001"].type == "LIGHT")
    check("a hidden entry is built hidden in viewport and render",
          bpy.data.objects["hid"].hide_viewport and bpy.data.objects["hid"].hide_render)
    check("a statement whose node did not arrive is reported", any("gone" in n and "did not arrive" in n for n in notices), notices)
    check("a light with no statement is reported and left", any("stray" in n and "no statement" in n for n in notices)
          and near(ghost_light.data.energy, 10.0), notices)

    # A keyed scale is its node's, and plays as it was keyed.
    fresh()
    scene = bpy.context.scene
    grown = empty("grown")
    for frame, size in ((1, 2.0), (11, 6.0)):
        grown.scale = (size, size, size)
        grown.keyframe_insert("scale", frame=frame)
    scene.frame_set(1)
    MayaSceneImport.build_lights({"version": ptk.HandoffManifest.VERSION, "lights": [entry(["grown"], statement())]}, [grown])
    seen = {frame: (scene.frame_set(frame), round(bpy.data.objects["grown"].matrix_world.to_scale().x, 4))[1] for frame in (1, 11)}
    check("a keyed scale plays as it is keyed", seen == {1: 2.0, 11: 6.0}, seen)

    # A Maya scene's own lights shine where they shine in Maya, through its file alone: an
    # area light under a turned group, and a spot that turns.
    import tempfile as _tempfile
    from mathutils import Matrix, Vector

    fresh()
    path = os.path.join(_tempfile.mkdtemp(prefix="btk_light_ma_"), "lit.ma")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('''//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "rig";
    setAttr ".r" -type "double3" 0 90 0 ;
createNode transform -n "plate" -p "rig";
    setAttr ".r" -type "double3" -90 0 0 ;
    setAttr ".s" -type "double3" 50 25 1 ;
createNode areaLight -n "plateShape" -p "plate";
createNode transform -n "spot";
createNode spotLight -n "spotShape" -p "spot";
createNode animCurveTA -n "spot_rx";
    setAttr -s 2 ".ktv[0:1]"  1 0 11 -90;
connectAttr "spot_rx.o" "spot.rx";
''')
    MayaSceneImport().import_scene(path)
    here = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))  # Maya's world, y up, as Blender's

    def shines(name, frame, axis=(0, 0, -1)):
        bpy.context.scene.frame_set(frame)
        obj = bpy.data.objects[name]
        return obj.type == "LIGHT" and list(obj.matrix_world.to_3x3().normalized() @ Vector(axis))

    for name, frame, axis, maya in (
        ("plate", 1, (0, 0, -1), (0, -1, 0)),  # straight down
        ("plate", 1, (1, 0, 0), (0, 0, -1)),  # its long side, turned with the group
        ("spot", 1, (0, 0, -1), (0, 0, -1)),
        ("spot", 11, (0, 0, -1), (0, -1, 0)),
    ):
        got = shines(name, frame, axis)
        check(f"{name} at {frame}: its {axis} is Maya's {maya}", got and near(got, list(here @ Vector(maya)), 1e-4), got)

    # From the sidecar file, as the bake template reads it.
    fresh()
    import json as _json

    node = empty("lamp")
    path = os.path.join(_tempfile.mkdtemp(prefix="btk_light_statements_"), "x.fbx.manifest.json")
    with open(path, "w", encoding="utf-8") as fh:
        _json.dump({"version": ptk.HandoffManifest.VERSION, "lights": [entry(["lamp"], statement())]}, fh)
    built, notices = MayaSceneImport.build_lights(path, [node])
    check("the sidecar's path is read", [o.name for o in built] == ["lamp"] and notices == [], notices)
    built, notices = MayaSceneImport.build_lights(path + ".missing", [])
    check("a missing sidecar builds nothing, quietly", built == [] and notices == [])

    # ------------------------------------------------------------- the bridge's writer

    fresh()
    grp = empty("grp.001")
    key = light("Key", "SPOT", parent=grp)
    key.rotation_euler = (math.radians(90), 0.0, 0.0)  # -Z turned to +Y
    off = light("Off", "POINT")
    off.hide_render = True
    dark = light("Dark", "POINT")
    dark.data.energy = 0.0
    oval = light("Oval", "AREA")
    oval.scale = (0.0, 1.0, 1.0)
    entries, notices = LS.entries()
    by = {"|".join(e["path"]): e for e in entries}
    check("an entry is keyed by the object names, root to node", "grp.001|Key" in by, sorted(by))
    e = by.get("grp.001|Key", {})
    check("a light off in renders is hidden", by.get("Off", {}).get("hidden") is True)
    check("a light at energy 0 is hidden", by.get("Dark", {}).get("hidden") is True)
    check("a visible light is not marked hidden", "hidden" not in e)
    check("a light it cannot state is left out and said", "Oval" not in by and any("Oval" in n for n in notices), notices)

    # MayaBridge writes the section, and ships the lights.
    from blendertk.env_utils.ma_file._said import SceneSaid
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge

    bridge = MayaBridge(maya_path="C:/fake/maya.exe")
    scratch_dir = _tempfile.mkdtemp(prefix="btk_light_send_")

    def stated(**params):
        return SceneSaid([grp, key]).read(keys=False, **params)

    got = [e["path"] for e in stated().get("lights", [])]
    check("the send states its light by its names, root to node", got == [["grp.001", "Key"]], got)
    check("a send without lights states none", "lights" not in stated(lights=False))
    from blendertk.env_utils.unity_bridge._unity_bridge import UnityBridge

    for wanted in (False, True):
        types = UnityBridge()._fbx_options({"INCLUDE_LIGHTS": wanted})["object_types"]
        check(f"an asset bridge ships lights where it is asked to ({wanted})", ("LIGHT" in types) is wanted, types)
    # The carrier states each light by the FBX convention, from the statement
    # the hand-off sends: a file opened alone reads the same light.
    carrier = os.path.join(scratch_dir, "carrier.fbx")
    bridge._export_fbx([grp, key], carrier, {"EMBED_TEXTURES": False, "INCLUDE_LIGHTS": True})
    sent = LS.entries([key])[0][0]
    carrier_file = ptk.FbxFile.load(carrier, raw_payloads=False)
    carried = {light["name"]: light["rows"] for light in carrier_file.lights()}.get("Key", {})
    sent_rows = ptk.MeshConvert.fbx_light_values(
        ptk.LightStatement.punctual(sent["light"]), carrier_file.meters_per_unit()
    )
    check(
        "an FBX states its light as the hand-off does, by the FBX convention",
        all(
            abs(carried.get(name, 0.0) - sent_rows[name]) <= 1e-6 * max(abs(sent_rows[name]), 1.0)
            for name in ("Intensity", "OuterAngle")
        ),
        (carried, sent_rows),
    )

    # --- a light's own numbers, as what drives one tells it ---
    # Added: 2026-12-22. What drove one was baked: each is a statement's key times a number.
    for kind, own in (("POINT", {"shadow_soft_size": 0.25}), ("SPOT", {"spot_size": 0.7, "shadow_soft_size": 0.5}), ("SUN", {"angle": 0.02}), ("AREA", {})):
        light = bpy.data.objects.new(f"told_{kind}", bpy.data.lights.new(f"told_{kind}", kind))
        bpy.context.scene.collection.objects.link(light)
        for name, value in {"energy": 40.0, "diffuse_factor": 0.5, "specular_factor": 0.25, **own}.items():
            setattr(light.data, name, value)
        light.data.exposure = 1.5
        light.scale = (1.0, 1.0, 1.0)
        said, told = LS.entries([light])[0][0]["light"], LS.stated(light)
        off = {path: (word, light.data.path_resolve(path) * times, said.get(word)) for path, (word, times) in told.items() if abs(light.data.path_resolve(path) * times - said.get(word, 1.0)) > 1e-5 * max(abs(said.get(word, 1.0)), 1.0)}
        check(f"stated: each number of a {kind} is its statement's key", not off and set(own) <= set(told) and "energy" in told and "color" not in told, (off, told))
    area = next(ob for ob in bpy.data.objects if ob.name == "told_AREA")
    check("stated: a plate's size, which its scale has a part in, is none", not {"size", "size_y"} & set(LS.stated(area)), LS.stated(area))

    # What a light's own node tree multiplies it by was left out (2026-12-23): Cycles draws it.
    lamp = next(ob for ob in bpy.data.objects if ob.name == "told_POINT")
    bare = LS.entries([lamp])[0][0]["light"]
    tree = btk.MatUtils.get_node_tree(lamp.data, create=True)
    emission = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeEmission")
    emission.inputs["Color"].default_value, emission.inputs["Strength"].default_value = (1.0, 0.5, 0.25, 1.0), 3.0
    entries, notices = LS.entries([lamp])
    said, told = entries[0]["light"], LS.stated(lamp)
    want = [a * b for a, b in zip(bare["color"], (1.0, 0.5, 0.25))]
    check("a light's Emission node multiplies its color and its strength", near(said["intensity"], bare["intensity"] * 3.0, 1e-4 * bare["intensity"]) and all(near(a, b) for a, b in zip(said["color"], want)) and not notices, (said, bare, notices))
    check("and so does what plays its energy", near(lamp.data.energy * told["energy"][1], said[told["energy"][0]], 1e-4 * said[told["energy"][0]]), (told, said))
    falloff = tree.nodes.new("ShaderNodeLightFalloff")
    tree.links.new(falloff.outputs["Linear"], emission.inputs["Strength"])
    entries, notices = LS.entries([lamp])
    check("a tree that is more than that is named, the light its own", near(entries[0]["light"]["intensity"], bare["intensity"], 1e-4 * bare["intensity"]) and any("Strength of its Emission" in line for line in notices), notices)

except Exception as e:
    traceback.print_exc()
    check("light statements test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
