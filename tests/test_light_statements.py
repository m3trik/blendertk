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
    pairs, notices = LS.read([ell])
    check("an ellipse is not stated", pairs == [], pairs)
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

    # A point with normalize off states its radiance at a radius; at radius 0
    # Cycles draws what UsdLux does not: reported, not stated.
    fresh()
    off = light("Raw", "POINT")
    off.data.normalize = False
    off.data.shadow_soft_size = 0.0
    pairs, notices = LS.read([off])
    check("a point with normalize off at radius 0 is not stated", pairs == [], pairs)
    check("a point with normalize off at radius 0 is reported by name",
          any("Raw" in n and "point normalize off" in n for n in notices), notices)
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
    check("a point with normalize off is not built (pending)",
          built.type == "EMPTY" and any("Raw" in n and "point normalize off" in n for n in notices), notices)
    built, notices = LS.build(node, statement(normalize=False, radius=0.05))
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

    # FBX route: nulls placed, rotation lost; the entry's aim turns each.
    fresh()
    grp = empty("grp")
    grp.rotation_euler = (0.0, 0.0, math.radians(90))
    key = empty("asset:key", parent=grp)
    key.location = (0.0, 2.0, 0.0)
    key.rotation_euler = (1.0, 0.5, 0.0)  # the exporter's reconciled turn
    key.scale = (4.0, 4.0, 4.0)
    tag = empty("tag", parent=key)
    tag.location = (0.0, 0.0, 1.0)
    fill = empty("fill.001")  # the importer's rename of a clash
    hid = empty("hid")
    ghost_light = light("stray", "POINT")
    bpy.context.view_layer.update()
    tag_world = tag.matrix_world.copy()
    sidecar = {
        "version": ptk.HandoffManifest.VERSION,
        "lights": [
            entry(["grp", "asset:key"], {"type": "RectLight", "intensity": 2.0, "normalize": True,
                                         "width": 1.0, "height": 0.5},
                  aim=[0.0, -1.0, 0.0], right=[1.0, 0.0, 0.0], axis_up="Y"),
            entry(["fill"], statement(intensity=4.0)),
            entry(["hid"], statement(), hidden=True),
            entry(["gone"], statement()),
        ],
    }
    imported = [grp, key, tag, fill, hid, ghost_light]
    built, notices = MayaSceneImport.build_lights(sidecar, imported)
    bpy.context.view_layer.update()
    names = sorted(o.name for o in built)
    check("each statement is built on the node of its path", names == ["asset:key", "fill.001", "hid"], names)
    keyl = bpy.data.objects["asset:key"]
    down = keyl.matrix_world.to_3x3() @ __import__("mathutils").Vector((0, 0, -1))
    xaxis = keyl.matrix_world.to_3x3() @ __import__("mathutils").Vector((1, 0, 0))
    check("a Y-up aim straight down turns the light to Blender's -Z", near(list(down.normalized()), [0.0, 0.0, -1.0], 1e-4), list(down))
    check("its right sets the roll", near(list(xaxis.normalized()), [1.0, 0.0, 0.0], 1e-4), list(xaxis))
    check("the aimed light keeps its place", near(list(keyl.matrix_world.translation), [-2.0, 0.0, 0.0], 1e-4), list(keyl.matrix_world.translation))
    check("the aimed light is at unit scale, its plate the world size",
          near(list(keyl.matrix_world.to_scale()), [1.0, 1.0, 1.0], 1e-4)
          and near(keyl.data.size, 1.0) and near(keyl.data.size_y, 0.5), (list(keyl.matrix_world.to_scale()), keyl.data.size))
    check("a child of the aimed light stays where it stood",
          near([list(r) for r in tag.matrix_world], [list(r) for r in tag_world], 1e-4))
    check("a renamed node meets its path", bpy.data.objects["fill.001"].type == "LIGHT")
    check("a hidden entry is built hidden in viewport and render",
          bpy.data.objects["hid"].hide_viewport and bpy.data.objects["hid"].hide_render)
    check("a statement whose node did not arrive is reported", any("gone" in n and "did not arrive" in n for n in notices), notices)
    check("a light with no statement is reported and left", any("stray" in n and "no statement" in n for n in notices)
          and near(ghost_light.data.energy, 10.0), notices)

    # From the sidecar file, as the bake template reads it.
    fresh()
    import json as _json
    import tempfile as _tempfile

    node = empty("lamp")
    path = os.path.join(_tempfile.mkdtemp(prefix="btk_light_statements_"), "x.fbx.manifest.json")
    with open(path, "w", encoding="utf-8") as fh:
        _json.dump({"version": ptk.HandoffManifest.VERSION, "lights": [entry(["lamp"], statement())]}, fh)
    built, notices = MayaSceneImport.build_lights(path, [node])
    check("the sidecar's path is read", [o.name for o in built] == ["lamp"] and notices == [], notices)
    built, notices = MayaSceneImport.build_lights(path + ".missing", [])
    check("a missing sidecar builds nothing, quietly", built == [] and notices == [])

    # USD route, end to end in Blender: the importer's lights are set, each once.
    fresh()
    scratch_dir = _tempfile.mkdtemp(prefix="btk_light_usd_")
    grp = empty("lgt")
    pt = light("key", "POINT", loc=(1.0, 0.0, 2.0), parent=grp)
    pt.data.energy, pt.data.shadow_soft_size = 40.0, 0.1
    sp = light("rim", "SPOT", loc=(0.0, 3.0, 1.0), parent=grp)
    sp.data.energy, sp.data.spot_size, sp.data.spot_blend = 25.0, math.radians(50), 0.0
    ar = light("fill", "AREA", loc=(-2.0, 0.0, 1.0))
    ar.data.shape, ar.data.size, ar.data.size_y = "RECTANGLE", 2.0, 0.5
    ar.data.energy = 60.0
    sn = light("sun", "SUN")
    sn.data.energy = 2.0
    mesh = bpy.data.objects.new("floor", bpy.data.meshes.new("floor"))
    bpy.context.scene.collection.objects.link(mesh)
    pairs, _ = LS.read()
    stated = {o.name: st for o, st in pairs}
    from blendertk.env_utils.usd import UsdUtils

    usd = os.path.join(scratch_dir, "payload.usd")
    # As a bridge writes it: one prim per object, no root prim (the hand-off's options).
    UsdUtils.export(usd, objects=list(bpy.context.scene.objects), **UsdUtils.INTERCHANGE_EXPORT_OPTIONS)
    sidecar = {
        "version": ptk.HandoffManifest.VERSION,
        "lights": [
            entry(UsdUtils.export_prim_path(o).strip("/").split("/"), st) for o, st in pairs
        ],
    }
    with open(usd + ".manifest.json", "w", encoding="utf-8") as fh:
        _json.dump(sidecar, fh)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    got = MayaSceneImport(log_level="WARNING").import_payload(usd, reduce_keys=False)
    lights_now = [o for o in bpy.data.objects if o.type == "LIGHT"]
    check("each light arrives once on the USD route", sorted(o.name for o in lights_now) == ["fill", "key", "rim", "sun"],
          sorted(o.name for o in bpy.data.objects))
    again = {o.name: st for o, st in LS.read()[0]}
    for name in ("key", "rim", "fill", "sun"):
        check(f"the USD route's {name} reads back its statement",
              name in again and same_statement(stated[name], again[name], 1e-4),
              (stated.get(name), again.get(name)))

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
    oval.data.shape = "ELLIPSE"
    entries, notices = LS.entries(aim=True)
    by = {"|".join(e["path"]): e for e in entries}
    check("an FBX entry is keyed by the object names, root to node", "grp.001|Key" in by, sorted(by))
    e = by.get("grp.001|Key", {})
    check("an FBX entry carries the light's aim and roll in Blender's axes",
          near(e.get("aim", []), [0.0, 1.0, 0.0], 1e-5) and near(e.get("right", []), [1.0, 0.0, 0.0], 1e-5)
          and e.get("axis_up") == "Z", e)
    check("a light off in renders is hidden", by.get("Off", {}).get("hidden") is True)
    check("a light at energy 0 is hidden", by.get("Dark", {}).get("hidden") is True)
    check("a visible light is not marked hidden", "hidden" not in e)
    check("a light it cannot state is left out and said", "Oval" not in by and any("Oval" in n for n in notices), notices)
    entries, _ = LS.entries([key], path=lambda o: UsdUtils.export_prim_path(o).strip("/").split("/"))
    check("a USD entry is keyed by the prim names, with no aim",
          entries and entries[0]["path"] == ["grp_001", "Key"] and "aim" not in entries[0], entries)

    # MayaBridge writes the section by its carrier, and ships the lights.
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge

    bridge = MayaBridge(maya_path="C:/fake/maya.exe")
    for ext, want in ((".fbx", ["grp.001", "Key"]), (".usd", ["grp_001", "Key"])):
        payload = os.path.join(scratch_dir, "send" + ext)
        bridge._write_manifest([grp, key], payload, include_lights=True)
        with open(payload + ".manifest.json", encoding="utf-8") as fh:
            written = _json.load(fh)
        got = [e["path"] for e in written.get("lights", [])]
        check(f"the {ext[1:].upper()} send states its light by the carrier's spelling", got == [want], got)
        os.remove(payload + ".manifest.json")
    bridge._write_manifest([grp, key], os.path.join(scratch_dir, "bare.fbx"), include_lights=False)
    with open(os.path.join(scratch_dir, "bare.fbx.manifest.json"), encoding="utf-8") as fh:
        check("a send without lights states none", "lights" not in _json.load(fh))
    types = bridge._fbx_options({})["object_types"]
    check("the Maya send's FBX writes its lights by default", "LIGHT" in types, types)
    check("a send that turns lights off writes none", "LIGHT" not in bridge._fbx_options({"INCLUDE_LIGHTS": False})["object_types"])
    from blendertk.env_utils.unity_bridge._unity_bridge import UnityBridge

    check("an asset bridge still ships no lights", "LIGHT" not in UnityBridge()._fbx_options({})["object_types"])
    check("the Maya send's USD writes its lights", bridge._usd_options({}).get("export_lights") is True)
    # The carrier states each light by the FBX convention, from the statement
    # its sidecar sends: a carrier opened alone reads the light the receiver
    # builds from the sidecar (which still wins: it builds every light it meets).
    carrier = os.path.join(scratch_dir, "carrier.fbx")
    bridge._export_fbx([grp, key], carrier, {"EMBED_TEXTURES": False})
    sent = LS.entries([key], aim=True)[0][0]
    carrier_file = ptk.FbxFile.load(carrier, raw_payloads=False)
    carried = {light["name"]: light["rows"] for light in carrier_file.lights()}.get("Key", {})
    sent_rows = ptk.MeshConvert.fbx_light_values(
        ptk.LightStatement.punctual(sent["light"]), carrier_file.meters_per_unit()
    )
    check(
        "the Maya send's carrier states its light as the sidecar does, by the FBX convention",
        all(
            abs(carried.get(name, 0.0) - sent_rows[name]) <= 1e-6 * max(abs(sent_rows[name]), 1.0)
            for name in ("Intensity", "OuterAngle")
        ),
        (carried, sent_rows),
    )

except Exception as e:
    traceback.print_exc()
    check("light statements test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
