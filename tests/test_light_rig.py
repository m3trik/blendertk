"""blendertk LightRig headless test: Blender's binding of pythontk's light rig engine.

The engine (normalize, compare, the record, the swap, the version 1 upgrade)
is pythontk's and tested there; this holds what Blender adds: collections as
groups, a version 2 light read and built through Blender's light statement
adapter and placed through the Z-up <-> Y-up change of basis and the scene's
``scale_length``, the overrides, and the honest report of what Blender cannot
build. Last, the two library rigs' proof: each, applied as version 1 built it
here, is the light its version 2 rebuild is, within 5 percent; and each,
rebuilt here, is the light Maya's version 1 built.

Run: blender --background --factory-startup --python blendertk/tests/test_light_rig.py
"""

import json
import math
import os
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

#: The two library rigs' shapes and the version 1 spellings (pythontk's fixtures).
RIGS = os.path.join(MONO, "pythontk", "tests", "fixtures", "light_rigs")
#: The proof's bound: the version 2 rebuild agrees with version 1's within it.
TOLERANCE = 0.05

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def close(a, b, tol=1e-4):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def fixture(name):
    with open(os.path.join(RIGS, name), encoding="utf-8") as f:
        return json.load(f)


scratch = tempfile.mkdtemp(prefix="btk_light_rig_")
try:
    import bpy
    from mathutils import Euler, Matrix, Vector

    import pythontk as ptk
    import blendertk as btk
    from blendertk.light_utils.light_statements import LightStatements

    # The version 1 upgrade's Blender maps (``light_rig_v1.json``, beside the payload).
    with open(
        os.path.join(os.path.dirname(sys.modules[ptk.LightRigPayload.__module__].__file__), "light_rig_v1.json"),
        encoding="utf-8",
    ) as f:
        V1 = json.load(f)["hosts"]["blender"]

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        store = ptk.PresetStore("light_rigs", user_dir=os.path.join(scratch, str(len(lines))))
        return btk.LightRig(store=store)

    def rig_group(name="LIGHT_RIG", parent=None):
        col = bpy.data.collections.new(name)
        (parent or bpy.context.scene.collection).children.link(col)
        return col

    def light(col, name, kind="SPOT", loc=(0, 0, 0)):
        obj = bpy.data.objects.new(name, bpy.data.lights.new(name, kind))
        col.objects.link(obj)
        obj.location = loc
        return obj

    def sphere(name, **values):
        """A version 2 sphere light (normalized: Blender's table refuses a
        point with normalize off at radius 0, which Cycles draws and UsdLux does not)."""
        return dict({"name": name, "type": "SphereLight", "normalize": True}, **values)

    def forward(obj):
        """*obj*'s -Z in Blender's world, unit length."""
        return list((btk.Matrices.authored_world(obj).to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized())

    # ------------------------------------------------------------- the binding
    check("binds pythontk's engine", issubclass(btk.LightRig, ptk.LightRig))
    check("the host is a LightRigHost", isinstance(btk.LightRig.HOST, ptk.LightRigHost))
    check(
        "every neutral setting maps",
        set(btk.LightRig.FRIENDLY) == set(ptk.LightRigLight.SETTINGS),
    )
    check(
        "version 1's tables are gone from the binding",
        not any(hasattr(btk.LightRig, n) for n in ("HOST_TYPES", "TYPES", "KELVIN_ATTRS", "NOTES"))
        and not any(hasattr(btk.LightRig.HOST, n) for n in ("defaults", "gobo_filter")),
    )
    check(
        "the version 1 upgrade reads this binding's override names",
        V1["neutral_settings"] == btk.LightRig.HOST_SETTINGS,
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assumed, checked = [], 0
    for kind in sorted(set(V1["neutral_types"].values())):
        data = bpy.data.lights.new("__probe", kind)
        for attr, default in V1["inputs"].values():
            prop = data.bl_rna.properties.get(attr)
            if prop is None:
                continue
            value = getattr(data, attr)
            value = list(value) if getattr(prop, "is_array", False) else value
            if prop.unit == "LENGTH":
                value = value * 100.0
            elif prop.unit == "ROTATION":
                value = math.degrees(value)
            want = default if isinstance(default, list) else [default]
            got = value if isinstance(value, list) else [value]
            if not close([float(v) for v in got], [float(v) for v in want], 1e-3):
                assumed.append((kind, attr, value, default))
            checked += 1
        if not math.isclose(data.temperature, V1["kelvin"]["default"]):
            assumed.append((kind, "temperature", data.temperature))
        if kind == "AREA":
            for attr, size in V1["sizes"].items():
                if not math.isclose(getattr(data, attr) * 100.0, size):
                    assumed.append((kind, attr, getattr(data, attr)))
        if kind == "SPOT" and not math.isclose(data.spot_blend, V1["edge"]["spot_blend"], abs_tol=1e-6):
            assumed.append((kind, "spot_blend", data.spot_blend))
        bpy.data.lights.remove(data)
    check(
        "each default the upgrade assumes is a fresh Blender light's",
        not assumed and checked > 15,
        (assumed, checked),
    )
    check(
        "what the upgrade carries of Blender is what LightStatements states, unsaid alike",
        V1["unsaid"] == {k: dict(v) for k, v in LightStatements._OWN.items()},
        (V1["unsaid"], LightStatements._OWN),
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    angles = set()
    for kind, own in LightStatements._OWN.items():
        data = bpy.data.lights.new("__probe", kind)
        angles |= {a for a in own if data.bl_rna.properties[a].unit == "ROTATION"}
        bpy.data.lights.remove(data)
    check("and each angle among them goes from degrees to radians", set(V1["radians"]) == angles, angles)

    # ------------------------------------------------------------- capture
    rig = fresh()
    col = rig_group()
    key = light(col, "Key", "SPOT", (1, 2, 3))
    key.data.energy = 500
    key.data.spot_size = math.radians(30)
    cap = rig.capture()
    entry = cap["lights"][0] if cap["lights"] else {}
    check("capture is version 2", cap.get("version") == 2, cap.get("version"))
    check("capture states the light in UsdLux's terms", entry.get("type") == "SphereLight", entry)
    check(
        "capture is meters, +Y up",
        close(entry.get("translate", []), [1.0, 3.0, -2.0]),
        entry.get("translate"),
    )
    check(
        "a Blender light's -Z down reads as rotateXYZ (-90, 0, 0)",
        close(entry.get("rotateXYZ", []), [-90.0, 0.0, 0.0]),
        entry.get("rotateXYZ"),
    )
    check(
        "the cone is the statement's half angle",
        abs(entry.get("shaping:cone:angle", 0) - 15.0) < 1e-4,
        entry.get("shaping:cone:angle"),
    )
    nits = ptk.LightFactors.to_statement("blender", "SPOT", 500.0, normalize=True, meters_per_unit=1.0).intensity
    check(
        "the energy reads through the factor table",
        math.isclose(entry.get("intensity", 0), nits, rel_tol=1e-9),
        (entry.get("intensity"), nits),
    )
    check(
        "the source names the host, its version and the table",
        cap.get("source") == {"host": "blender", "version": bpy.app.version_string, "table": ptk.LightFactors.VERSION},
        cap.get("source"),
    )

    # ------------------------------------------------------------- save / applied
    rig.save("one", description="first")
    check("save records the scene's rig", rig.applied() == ("one", False), rig.applied())
    check("save fills the library entry", rig.store.info("one").get("lights") == 1)
    saved = rig.store.load("one")
    check(
        "a saved rig is version 2 naming its reader",
        saved["version"] == 2 and saved["source"]["host"] == "blender",
        saved.get("source"),
    )
    key.location.x = 5
    check("an edit reads as edited", rig.applied() == ("one", True), rig.applied())

    # ------------------------------------------------------------- apply
    outside = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    bpy.context.scene.collection.objects.link(outside)
    report = rig.apply(
        {
            "version": 2,
            "lights": [
                sphere("Fill", translate=[0, 1, 0], intensity=0.5),
                sphere(
                    "Warm",
                    **{
                        "shaping:cone:angle": 20,
                        "enableColorTemperature": True,
                        "colorTemperature": 3200,
                        "attrs": {"maya": {"penumbraAngle": 5}},
                    },
                ),
            ],
            "existing": {"Lamp": {"intensity": 7.0}},
        },
        name="two",
    )
    check("apply builds the rig's lights", sorted(report["lights"]) == ["Fill", "Warm"], report)
    check("the old lights went", "Key" not in bpy.data.objects)
    check("a light outside the group stays", "Lamp" in bpy.data.objects)
    fill = bpy.data.objects["Fill"]
    check(
        "a Y-up meter position lands Z-up in Blender units",
        close(tuple(fill.location), (0.0, 0.0, 1.0)),
        tuple(fill.location),
    )
    energy = ptk.LightFactors.from_statement("blender", "POINT", 0.5, True, meters_per_unit=1.0).intensity
    check(
        "the statement's intensity lands through the factor table",
        math.isclose(fill.data.energy, energy, rel_tol=1e-6),
        (fill.data.energy, energy),
    )
    warm = bpy.data.objects["Warm"].data
    check("a cone builds a spot", warm.type == "SPOT", warm.type)
    check(
        "a color temperature sets Blender's",
        warm.use_temperature and abs(warm.temperature - 3200) < 1e-3,
    )
    check("the half angle lands as Blender's full cone", abs(warm.spot_size - math.radians(40)) < 1e-5)
    check(
        "another host's setting is said, not guessed",
        any("Warm" in s and "penumbraAngle" in s for s in report["notices"]),
        report["notices"],
    )
    check("an override lands", outside.data.energy == 7.0)
    check("the lights sit in the group", set(bpy.data.collections["LIGHT_RIG"].objects.keys()) == {"Fill", "Warm"})
    check("swap back is armed", rig.can_swap_back())

    # ------------------------------------------------------------- compare / swap back
    check("compare names what changes", "+ Key (SphereLight)" in rig.compare("one"), rig.compare("one"))
    back = rig.swap_back()
    check("swap back rebuilds the outgoing rig", back["lights"] == ["Key"], back)
    check(
        "swap back keeps the outgoing rig's edit",
        close(tuple(bpy.data.objects["Key"].location), (5.0, 2.0, 3.0)),
        tuple(bpy.data.objects["Key"].location),
    )
    check("swap back restores an override", abs(outside.data.energy - 10.0) < 1e-6, outside.data.energy)
    check("swap back names the rig it returned to", rig.applied() == ("one", False), rig.applied())
    check("the scene's rigs", rig.scene_rigs() == [("LIGHT_RIG", "one")], rig.scene_rigs())

    # ------------------------------------------------------------- round trip
    rig = fresh()
    parent = rig_group("RIGS")
    col = rig_group("LOOK", parent)
    area = light(col, "Soft", "AREA", (0.5, -1.0, 2.0))
    area.rotation_mode = "YXZ"
    area.rotation_euler = (0.3, -0.7, 1.1)
    area.scale = (2.0, 1.0, 1.0)
    area.data.size = 0.25
    area.visible_camera = not area.visible_camera
    area.hide_render = True
    area.data["note"] = "kept"
    before = rig.capture("LOOK")
    _, said = rig.HOST.capture_lights("LOOK")
    loc, rot, _ = area.matrix_basis.decompose()  # matrix_world follows only a depsgraph update
    rig.save("look", group="LOOK")
    rig.apply("look", group="LOOK")
    after = rig.capture("LOOK")
    check("a rig round-trips unchanged", rig.diff(before, after) == [], rig.diff(before, after))
    rebuilt = bpy.data.objects["Soft"]
    loc2, rot2, scale2 = rebuilt.matrix_basis.decompose()
    check(
        "the rebuilt light sits and faces where it was",
        close(loc, loc2) and abs(abs(rot.dot(rot2)) - 1.0) < 1e-6,
        (tuple(loc2), tuple(rot2)),
    )
    check(
        "the plate keeps its world size, the scale folded in",
        close(scale2, (1, 1, 1))
        and rebuilt.data.shape == "RECTANGLE"
        and close((rebuilt.data.size, rebuilt.data.size_y), (0.5, 0.25), 1e-6),
        (tuple(scale2), rebuilt.data.shape, rebuilt.data.size, rebuilt.data.size_y),
    )
    check("hidden carries", rebuilt.hide_render is True)
    check("a user property carries", rebuilt.data.get("note") == "kept", dict(rebuilt.data))
    check(
        "ray visibility is said, not carried",
        any("Soft" in s and "visible_camera" in s for s in said),
        said,
    )
    check(
        "the group keeps its place under its parent",
        "LOOK" in bpy.data.collections["RIGS"].children,
    )

    # ------------------------------------------------------------- units
    rig = fresh()
    bpy.context.scene.unit_settings.scale_length = 0.01  # one Blender unit is a centimeter
    rig.apply({"version": 2, "lights": [sphere("C", translate=[1, 0, 0], radius=0.05)]})
    c = bpy.data.objects["C"]
    check(
        "a scene of centimeter units takes centimeters",
        close(tuple(c.location), (100.0, 0.0, 0.0)) and abs(c.data.shadow_soft_size - 5.0) < 1e-6,
        (tuple(c.location), c.data.shadow_soft_size),
    )
    check(
        "and captures them back as meters",
        close(rig.capture()["lights"][0]["translate"], [1.0, 0.0, 0.0]),
        rig.capture()["lights"][0]["translate"],
    )

    # ------------------------------------------------------------- what does not carry
    rig = fresh()
    report = rig.apply(
        {"version": 2, "lights": [{"name": "Cyl", "type": "CylinderLight", "length": 1.0, "radius": 0.1}]}
    )
    check(
        "a type Blender has no light for is left out and said",
        any("Cyl" in s and "CylinderLight" in s for s in report["skipped"]) and "Cyl" not in bpy.data.objects,
        report,
    )
    report = rig.apply({"version": 1, "lights": [{"name": "M", "type": "spotLight", "attrs": {"coneAngle": 40}}]})
    m = bpy.data.objects.get("M")
    check(
        "a version 1 rig Maya saved builds here, said once at the door",
        "version 1 to 2" in report["notices"][0]
        and m is not None
        and m.data.type == "SPOT"
        and abs(m.data.spot_size - math.radians(40)) < 1e-5,
        report,
    )
    rig.apply({"version": 1, "host": "blender", "lights": [{"name": "G", "type": "spot", "aim": [0, 0, -100]}]})
    check(
        "a version 1 aim lands as the light's -Z",
        close(forward(bpy.data.objects["G"]), [0.0, 1.0, 0.0]),
        forward(bpy.data.objects["G"]),
    )
    applied = rig.apply(fixture("v1_rigs.json")["gobo"])
    said = " ".join(applied["notices"])
    check(
        "a version 1 gobo is left out, named with its cure",
        "PATTERN" in said and "gobo" in said and "PATTERN" not in bpy.data.objects,
        said,
    )

    # ------------------------------------------------------------- a version 1 library rig
    rig = fresh()
    v1 = fixture("v1_rigs.json")["second_host"]
    rig.store.save("old", v1)
    report = rig.apply("old")
    check("a version 1 library rig applies, its notice first", "version 1 to 2" in report["notices"][0], report["notices"][:1])
    check("the library file stays as it was", rig.store.load("old")["version"] == 1)
    check("it compares clean once applied", rig.compare("old") == [], rig.compare("old"))
    rig.save("old", group=v1["group"])
    check("it saves as version 2", rig.store.load("old")["version"] == 2)
    check("and reads as the scene's rig", rig.applied(v1["group"]) == ("old", False), rig.applied(v1["group"]))

    # ------------------------------------------------------------- overrides
    rig = fresh()
    lamp = bpy.data.objects.new("Bulb", bpy.data.lights.new("Bulb", "POINT"))
    bpy.context.scene.collection.objects.link(lamp)
    mesh = bpy.data.objects.new("Shade", bpy.data.meshes.new("Shade"))
    bpy.context.scene.collection.objects.link(mesh)
    driven = lamp.data.driver_add("color", 0)
    driven.driver.expression = "0.5"
    lamp.data.shadow_soft_size = 0.25
    lamp.data.keyframe_insert("shadow_soft_size", frame=1)
    report = rig.apply(
        {
            "version": 2,
            "lights": [],
            "fixtures": [{"name": "shade", "mode": "lamp", "meshes": ["Shade"], "lamps": {"Bulb": 40}}],
            "existing": {"Bulb": {"color": [1, 0, 0], "shadow_soft_size": 50.0}, "Ghost": {"energy": 1}},
        }
    )
    check("a fixture's lamp turns on", lamp.data.energy == 40)
    check("a fixture's mesh stops lighting the room", mesh.visible_diffuse is False)
    check("a driven plug is left alone and said", any("Bulb.color: driven" in s for s in report["skipped"]), report["skipped"])
    # The keys were looked for in ``Action.fcurves``, which Blender 5 has not: the value was
    # written, and the next frame played the key over it without a word.
    check(
        "a keyed plug is left alone and said",
        any("Bulb.shadow_soft_size: animated" in s for s in report["skipped"]) and lamp.data.shadow_soft_size == 0.25,
        (report["skipped"], lamp.data.shadow_soft_size),
    )
    check("a missing node is said", any(s.startswith("Ghost: not in the scene") for s in report["skipped"]), report["skipped"])
    rig.swap_back()
    check("swap back puts the fixture back", lamp.data.energy == 10.0 and mesh.visible_diffuse is True)

    # ------------------------------------------------------------- remove
    rig = fresh()
    col = rig_group()
    shared = light(col, "Shared", "POINT")
    bpy.context.scene.collection.objects.link(shared)
    light(col, "Own", "POINT")
    removed = rig.remove()
    check("remove deletes the group", removed == ["LIGHT_RIG"] and "LIGHT_RIG" not in bpy.data.collections)
    check("remove deletes a light only the group held", "Own" not in bpy.data.objects and "Own" not in bpy.data.lights)
    check("remove keeps a light linked elsewhere", "Shared" in bpy.data.objects)
    check("remove of no group removes nothing", rig.remove() == [])

    # ------------------------------------------------------------- the library rigs' proof
    # Measured on Blender's values through the light factor table: each light
    # is read by Blender's light statement adapter and compared by what
    # reaches the room -- each channel of intensity times 2 to the exposure
    # times color (times the area where normalize is off) -- and by where it
    # stands, where it emits, its cone and its size. The table is the
    # renderer's own measurement, so this holds the render's agreement
    # without a render's noise.

    def reach(statement):
        s = ptk.LightStatement.resolved(statement)
        scale = float(s["intensity"]) * 2.0 ** float(s["exposure"])
        if not s["normalize"]:
            if s["type"] == "RectLight":
                scale *= float(s["width"]) * float(s["height"])
            elif s["type"] == "DiskLight":
                scale *= math.pi * float(s["radius"]) ** 2
        return [scale * float(c) for c in s["color"]]

    def shape(a, b):
        """The largest relative difference between two statements' measures."""
        ra, rb = reach(a), reach(b)
        peak = max(max(abs(v) for v in ra), 1e-30)
        out = {"reach": max(abs(x - y) / peak for x, y in zip(ra, rb)), "cone": 0.0, "size": 0.0}
        if "shaping:cone:angle" in a or "shaping:cone:angle" in b:
            ca, cb = (float(x.get("shaping:cone:angle", 90.0)) for x in (a, b))
            out["cone"] = abs(ca - cb) / max(ca, cb)
        for k in ("width", "height", "radius"):
            if k in a and k in b and max(a[k], b[k]) > 0:
                out["size"] = max(out["size"], abs(a[k] - b[k]) / max(a[k], b[k]))
        return out

    def stands(where_a, facing_a, where_b, facing_b):
        where = math.dist(where_a, where_b) / max(1.0, math.dist(where_a, (0, 0, 0)))
        return {"where": where, "facing": 1.0 - sum(x * y for x, y in zip(facing_a, facing_b))}

    def build_v1(light, group):
        """*light* (version 1, neutral spelling) built as version 1's ``btk.LightRig`` built it."""
        kind = V1["neutral_types"][light["type"]]
        obj = bpy.data.objects.new(light["name"] + "__v1", bpy.data.lights.new(light["name"], kind))
        group.objects.link(obj)
        rot = light.get("rot")
        if rot is None and light.get("aim"):
            rot = ptk.LightRig.aim_rotation(light["pos"], light["aim"])
        to_z = Matrix(((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))).transposed()
        pos = [v / 100.0 for v in light.get("pos") or (0, 0, 0)]
        euler = Euler([math.radians(a) for a in rot or (0, 0, 0)], "XYZ")
        obj.rotation_mode = "XYZ"
        obj.matrix_world = Matrix.LocRotScale(to_z @ Vector(pos), (to_z @ euler.to_matrix()).to_quaternion(), None)
        if light.get("scale"):
            obj.scale = light["scale"]
        for setting, attr in V1["neutral_settings"].items():
            if setting not in light:
                continue
            prop = obj.data.bl_rna.properties.get(attr) or obj.bl_rna.properties.get(attr)
            if prop is None:
                continue  # version 1 said it and left it out (penumbra, spread)
            value = light[setting]
            if prop.unit == "LENGTH":
                value = value / 100.0
            elif prop.unit == "ROTATION":
                value = math.radians(value)
            setattr(obj.data if obj.data.bl_rna.properties.get(attr) else obj, attr, value)
        return obj

    def y_up_forward(light):
        """A version 1 light's -Z in Blender's world, from its own spelling (Y-up)."""
        if light.get("rot") is None and light.get("aim"):
            d = [a - p for a, p in zip(light["aim"], light["pos"])]
        else:
            d = list(Euler([math.radians(a) for a in light.get("rot") or (0, 0, 0)], "XYZ").to_matrix() @ Vector((0, 0, -1)))
        n = math.sqrt(sum(v * v for v in d)) or 1.0
        return [d[0] / n, -d[2] / n, d[1] / n]

    def agreement(name):
        """Each light of library rig *name*, built as version 1 built it here, against its version 2 rebuild."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        store = ptk.PresetStore("light_rigs", user_dir=os.path.join(scratch, "proof_" + name))
        proof = btk.LightRig(store=store)
        v1 = dict(fixture(f"{name}_v1.json"), host="blender")  # as Blender saved it
        group = rig_group("V1_RIG")
        built = {light["name"]: build_v1(light, group) for light in v1["lights"]}
        report = proof.apply(v1, group="V2_RIG", name=name, snapshot=False)
        ok = "version 1 to 2" in report["notices"][0] and sorted(report["lights"]) == sorted(built)
        worst = {}
        for light_name, obj_1 in built.items():
            obj_2 = bpy.data.objects[light_name]
            (pair_1,), _ = LightStatements.read([obj_1])
            (pair_2,), _ = LightStatements.read([obj_2])
            got = shape(pair_1[1], pair_2[1])
            m1, m2 = btk.Matrices.authored_world(obj_1), btk.Matrices.authored_world(obj_2)
            got.update(stands(m1.translation, forward(obj_1), m2.translation, forward(obj_2)))
            for k, v in got.items():
                worst[k] = max(worst.get(k, 0.0), v)
        print(f"[v1 -> v2, Blender] {name}: {len(built)} lights; worst " + ", ".join(f"{k} {v:.2e}" for k, v in sorted(worst.items())))
        return ok, worst, report

    def across(name):
        """Each light of library rig *name* as Maya saved it, rebuilt here, against
        the light Maya's version 1 built (its statement through Maya's table:
        mayatk's proof holds the two agree) and version 1's own placement."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        store = ptk.PresetStore("light_rigs", user_dir=os.path.join(scratch, "across_" + name))
        proof = btk.LightRig(store=store)
        v1 = fixture(f"{name}_v1.json")
        v2, _ = ptk.LightRigPayload.upgrade(v1, name)
        report = proof.apply(v1, group="V2_RIG", name=name, snapshot=False)
        stated = {light["name"]: light for light in v2["lights"]}
        spelled = {light["name"]: light for light in v1["lights"]}
        worst = {}
        for light_name, light in stated.items():
            obj = bpy.data.objects[light_name]
            (pair,), _ = LightStatements.read([obj])
            got = shape(light, pair[1])
            pos = spelled[light_name].get("pos") or (0, 0, 0)
            got.update(
                stands(
                    (pos[0] / 100.0, -pos[2] / 100.0, pos[1] / 100.0),
                    y_up_forward(spelled[light_name]),
                    btk.Matrices.authored_world(obj).translation,
                    forward(obj),
                )
            )
            for k, v in got.items():
                worst[k] = max(worst.get(k, 0.0), v)
        print(f"[v1 Maya -> v2 Blender] {name}: {len(stated)} lights; worst " + ", ".join(f"{k} {v:.2e}" for k, v in sorted(worst.items())))
        return sorted(report["lights"]) == sorted(stated), worst, report

    for rig_name in ("rig_h4", "rig_p6"):
        ok, worst, report = agreement(rig_name)
        check(f"{rig_name}: version 1 as built here rebuilds as version 2", ok, report)
        check(
            f"{rig_name}: each light agrees within 5% (version 1 here -> version 2 here)",
            all(v <= TOLERANCE for v in worst.values()),
            worst,
        )
        ok, worst, report = across(rig_name)
        check(f"{rig_name}: Maya's rig builds here whole", ok, report)
        check(
            f"{rig_name}: each light agrees within 5% (version 1 in Maya -> version 2 here)",
            all(v <= TOLERANCE for v in worst.values()),
            worst,
        )

except Exception as e:
    traceback.print_exc()
    check("light rig test raised", False, repr(e))
finally:
    shutil.rmtree(scratch, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
