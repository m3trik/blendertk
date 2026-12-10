"""blendertk USD export lights headless test: every ``btk.UsdUtils.export``
runs ``ptk.UsdLightPass`` on the file it wrote, so each light prim states the
statement ``btk.LightStatements`` reads, keyed by the prim the writer gave it,
merged or not, at the scene's unit. Also pins what Blender's writer itself
writes for a light (the values the pass replaces): a Blender upgrade that
changes them fails here until the pass's keying is checked again.

Run: blender --background --factory-startup --python blendertk/tests/test_usd_lights.py
"""

import logging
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

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


def near(a, b, tol=1e-5):
    if isinstance(a, (list, tuple)) or hasattr(a, "__len__"):
        return len(a) == len(b) and all(near(x, y, tol) for x, y in zip(a, b))
    return abs(float(a) - float(b)) <= tol * max(1e-6, abs(float(b)))


#: Each size key's local axes, per type: the prim's world scale along them.
AXES = {
    "SphereLight": {"radius": (0, 1, 2)},
    "DiskLight": {"radius": (0, 1)},
    "RectLight": {"width": (0,), "height": (1,)},
    "DistantLight": {},
}

tmp = tempfile.mkdtemp(prefix="btk_usd_lights_")
try:
    import bpy
    from pxr import Usd, UsdGeom

    import pythontk as ptk
    import blendertk as btk
    from blendertk.env_utils.usd import UsdUtils

    LS = btk.LightStatements
    said = []

    class _Keep(logging.Handler):
        def emit(self, record):
            said.append(record.getMessage())

    logging.getLogger("blendertk.env_utils.usd").addHandler(_Keep(level=logging.WARNING))

    def light(name, kind, parent=None, **data):
        obj = bpy.data.objects.new(name, bpy.data.lights.new(name + "_lamp", kind))
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent
        for key, value in data.items():
            setattr(obj.data, key, value)
        return obj

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    def build(scale):
        """One light of each kind, sizes set in meters, at *scale_length*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        units = bpy.context.scene.unit_settings
        units.system, units.scale_length = "METRIC", scale
        bu = 1.0 / scale  # Blender units in a meter
        grp = empty("lgt")
        grp.location = (0.0, 0.0, 1.0 * bu)
        lights = {
            "key": light("key", "POINT", grp, energy=10.0, shadow_soft_size=0.05 * bu),
            "rim": light("rim.001", "SPOT", energy=5.0, spot_size=math.radians(40.0), spot_blend=0.0,
                         color=(1.0, 0.5, 0.25), shadow_soft_size=0.0),
            "fill": light("fill", "AREA", energy=8.0, shape="RECTANGLE", size=0.5 * bu, size_y=0.2 * bu),
            "disk": light("disk", "AREA", energy=8.0, shape="DISK", size=0.4 * bu),
            "sun": light("sun", "SUN", energy=2.0, angle=math.radians(1.0)),
            "hub": light("hub", "POINT", energy=1.0),  # a light with a child object
            "twin": light("twin", "POINT", empty("a"), energy=1.0),
            "twin2": light("twin.001", "POINT", empty("b"), energy=2.0),
        }
        lights["fill"].scale = (2.0, 1.0, 1.0)
        empty("hub_child", lights["hub"])
        crate = bpy.data.objects.new("crate", bpy.data.meshes.new("crate"))
        bpy.context.scene.collection.objects.link(crate)
        return lights

    def problems(stage, path, statement):
        """What the prim at *path* states other than *statement*."""
        prim = stage.GetPrimAtPath(path)
        if not prim:
            return [f"no prim at {path}"]
        out = []
        if prim.GetTypeName() != statement["type"]:
            out.append(("type", prim.GetTypeName()))
        mpu = UsdGeom.GetStageMetersPerUnit(stage)
        m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.EarliestTime())
        world = [m.GetRow3(i).GetLength() for i in range(3)]
        for key, value in statement.items():
            if key in ("type", "attrs"):
                continue
            attr = prim.GetAttribute(ptk.LightStatement.usd_attribute(key))
            got = attr.Get()
            if got is None:
                out.append((key, "missing"))
                continue
            if key == "intensity":
                got = got / ptk.UsdLightPass.intensity_scale(statement, mpu)
            elif key in AXES[statement["type"]]:
                along = AXES[statement["type"]][key]
                got = got * mpu * sum(world[a] for a in along) / len(along)
            if isinstance(value, bool):
                if bool(got) is not value:
                    out.append((key, got, value))
            elif not near(got, value):
                out.append((key, got, value))
            if key == "color" and attr.GetColorSpace() != ptk.UsdLightPass.COLOR_SPACE:
                out.append(("colorSpace", attr.GetColorSpace()))
        return out

    def export(name, **kw):
        del said[:]
        path = os.path.join(tmp, name)
        opts = dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, **kw.pop("opts", {}))
        return UsdUtils.export(path, **dict(kw, **opts))

    # ------------------------------------------------- each light, merged or not, at two units
    for scale in (1.0, 0.01):
        lights = build(scale)
        pairs, _ = LS.read(list(lights.values()))
        stated = {o.name: st for o, st in pairs}
        check(f"[{scale}] every light reads", len(stated) == len(lights), sorted(stated))
        for merged in (True, False):
            tag = f"[{scale}, {'merged' if merged else 'unmerged'}]"
            out = export(f"lights_{scale}_{merged}.usda", selection_only=False, opts={"merge_parent_xform": merged})
            stage = Usd.Stage.Open(out)
            check(f"{tag} the stage states the scene's unit", near(UsdGeom.GetStageMetersPerUnit(stage), scale))
            key_path = UsdUtils.light_prim_path(lights["key"], stage, "")
            check(f"{tag} a light's prim is the writer's", key_path == ("/lgt/key" if merged else "/lgt/key/key_lamp"), key_path)
            for name, obj in lights.items():
                path = UsdUtils.light_prim_path(obj, stage, "")
                wrong = problems(stage, path, stated[obj.name]) if path else ["no light prim"]
                check(f"{tag} {name} states its statement", not wrong, (path, wrong))
            check(f"{tag} nothing is left unstated", not [s for s in said if "no prim" in s or "no statement" in s], said)
            del stage

    # ------------------------------------------------------------- a deliverable, a package
    lights = build(1.0)
    stated = {o.name: st for o, st in LS.read(list(lights.values()))[0]}
    out = export("deliv.usda", selection_only=False, single_root=True, opts=dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS))
    stage = Usd.Stage.Open(out)
    for name, obj in lights.items():
        path = UsdUtils.light_prim_path(obj, stage, "/deliv")
        check(f"[deliverable] {name} states its statement under the root",
              path and path.startswith("/deliv/") and not problems(stage, path, stated[obj.name]), path)
    del stage
    out = export("pkg.usdz", selection_only=False)
    stage = Usd.Stage.Open(out)
    wrong = {n: problems(stage, UsdUtils.light_prim_path(o, stage, "") or "/none", stated[o.name]) for n, o in lights.items()}
    check("[usdz] each light states its statement inside the package", not any(wrong.values()), wrong)
    del stage

    # ------------------------------------------------------------- a selection; a hidden light
    out = export("sel.usda", objects=[lights["key"]], selection_only=True)
    stage = Usd.Stage.Open(out)
    check("[selection] its light states its statement", not problems(stage, "/lgt/key", stated["key"]))
    check("[selection] it says nothing of the lights it left out", not [s for s in said if "light" in s.lower()], said)
    del stage
    lights["sun"].hide_set(True)
    out = export("hidden.usda", selection_only=False, include_hidden=False)
    stage = Usd.Stage.Open(out)
    check("[hidden left out] the light it did not write is not named", not [s for s in said if "sun" in s], said)
    check("[hidden left out] the others still state theirs", not problems(stage, "/fill", stated["fill"]))
    del stage
    lights["sun"].hide_set(False)

    # ------------------------------------------------------------- an animated light
    fill = lights["fill"]
    fill.data.energy = 8.0
    fill.data.keyframe_insert("energy", frame=1)
    fill.data.energy = 16.0
    fill.data.keyframe_insert("energy", frame=5)
    out = export("anim.usda", selection_only=False, frame_range=(1, 5), opts={"export_animation": True})
    stage = Usd.Stage.Open(out)
    path = UsdUtils.light_prim_path(fill, stage, "")
    check("[animated] the light is one prim, its object's, as a still one is", path == "/fill", path)
    attr = stage.GetPrimAtPath(path or "/none").GetAttribute("inputs:intensity")
    check("[animated] its energy is sampled at each frame", attr and attr.GetTimeSamples() == [1.0, 2.0, 3.0, 4.0, 5.0],
          attr and attr.GetTimeSamples())
    for frame in (1, 5):
        bpy.context.scene.frame_set(frame)
        st = LS.read([fill])[0][0][1]
        got = attr.Get(Usd.TimeCode(frame)) / ptk.UsdLightPass.intensity_scale(st, UsdGeom.GetStageMetersPerUnit(stage))
        check(f"[animated] frame {frame} states the statement then", near(got, st["intensity"]), (got, st["intensity"]))
    others = {n: problems(stage, UsdUtils.light_prim_path(o, stage, "") or "/none", stated[o.name])
              for n, o in lights.items() if n != "fill"}
    check("[animated] the still lights state theirs", not any(others.values()), others)
    check("[animated] nothing animated is written still", not [s for s in said if "animated" in s], said)
    del stage

    # The Maya send keys its sidecar to the light's object: one prim (ptk.UsdObjects).
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge

    entries = MayaBridge(maya_path="C:/fake/maya.exe")._manifest_lights([fill], out)
    check("[animated send] the sidecar names the light by its object", [e["path"] for e in entries] == [["fill"]],
          [e["path"] for e in entries])

    # ------------------------------------------------------------- a plate whose world scale animates
    # Bug: an area light's sizes were read at the current frame alone, and the
    # pass divides a still size by the scale at each transform sample, so the
    # plate's world size held still while its scale grew. Keys on the light,
    # and a constraint on a parent (Copy Scale of a keyed empty), each scale
    # a plate 1 to 2 over frames 1-10. Added: 2026-12-05.
    lights = build(1.0)
    fill, disk = lights["fill"], lights["disk"]
    grip, holder = empty("grip"), empty("holder")
    holder.constraints.new("COPY_SCALE").target = grip
    disk.parent = holder
    for frame, s in ((1, 1.0), (10, 2.0)):
        fill.scale = grip.scale = (s, s, s)
        fill.keyframe_insert("scale", frame=frame)
        grip.keyframe_insert("scale", frame=frame)
    bpy.context.scene.frame_set(1)
    out = export("anim_scale.usda", selection_only=False, frame_range=(1, 10), opts={"export_animation": True})
    stage = Usd.Stage.Open(out)

    def world_size(path, key, frame, stage=stage):  # bound now: the stage is released below
        """The world size *key* of the light prim at *path* states at *frame*, meters."""
        prim = stage.GetPrimAtPath(path)
        m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode(frame))
        world = [m.GetRow3(i).GetLength() for i in range(3)]
        along = AXES[prim.GetTypeName()][key]
        value = prim.GetAttribute(ptk.LightStatement.usd_attribute(key)).Get(Usd.TimeCode(frame))
        return value * UsdGeom.GetStageMetersPerUnit(stage) * sum(world[a] for a in along) / len(along)

    for name, key, size in (("fill", "width", 0.5), ("fill", "height", 0.2), ("disk", "radius", 0.2)):
        path = UsdUtils.light_prim_path(lights[name], stage, "") or "/none"
        got = [world_size(path, key, f) for f in (1, 10)]
        check(f"[animated scale] the {name}'s world {key} grows with its scale", near(got, [size, 2.0 * size]), got)
    check("[animated scale] nothing animated is written still", not [s for s in said if "animated" in s], said)
    del stage

    # ------------------------------------------------------------- what the writer itself writes
    lights = build(1.0)
    raw = os.path.join(tmp, "raw.usda")
    with btk.CoreUtils.window_context_override():
        bpy.ops.wm.usd_export(filepath=raw, selected_objects_only=False, export_animation=False,
                              merge_parent_xform=True, root_prim_path="")
    stage = Usd.Stage.Open(raw)
    version = tuple(bpy.app.version[:2])
    check("[writer] Blender 5.1 (else: check what it writes for a light, then the pass's keying)", version == (5, 1), version)

    def raw_value(path, name, stage=stage):  # bound now: the stage is released below
        return stage.GetPrimAtPath(path).GetAttribute(name).Get()

    check("[writer] a point's intensity is energy / pi", near(raw_value("/lgt/key", "inputs:intensity"), 10.0 / math.pi))
    check("[writer] a point's radius is Blender units", near(raw_value("/lgt/key", "inputs:radius"), 0.05))
    check("[writer] a spot's cone is its half angle", near(raw_value("/rim_001", "inputs:shaping:cone:angle"), 20.0))
    check("[writer] an area's intensity is energy / pi, its plate unscaled",
          near(raw_value("/fill", "inputs:intensity"), 8.0 / math.pi) and near(raw_value("/fill", "inputs:width"), 0.5))
    check("[writer] a disk's radius is half its size", near(raw_value("/disk", "inputs:radius"), 0.2))
    check("[writer] a sun's intensity is its strength / 4", near(raw_value("/sun", "inputs:intensity"), 0.5))
    check("[writer] a sun's angle is half Blender's", near(raw_value("/sun", "inputs:angle"), 0.5))
    check("[writer] every light is written normalized", all(
        raw_value(p, "inputs:normalize") for p in ("/lgt/key", "/rim_001", "/fill", "/disk", "/sun")))
    del stage

except Exception as e:
    traceback.print_exc()
    check("USD lights test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
