"""blendertk duplicate_linear / duplicate_radial / duplicate_grid headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_duplicate.py
"""

import sys
import os
import math
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (HERE, REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import blendertk as btk
    from mathutils import Vector
    from scene_states import linked, tried

    # ---- surface: engines are class-only (not flat on btk), matching mayatk
    check(
        "duplicate engines are class-only (not flat on btk)",
        callable(btk.DuplicateLinear.duplicate_linear)
        and callable(btk.DuplicateRadial.duplicate_radial)
        and callable(btk.DuplicateGrid.duplicate_grid)
        and not any(
            hasattr(btk, n)
            for n in ("duplicate_linear", "duplicate_radial", "duplicate_grid")
        ),
    )

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def cube_at(x=0.0, y=0.0, z=0.0, size=2.0):
        bpy.ops.mesh.primitive_cube_add(size=size, location=(x, y, z))
        return bpy.context.active_object

    # ---- linear: count, last copy gets the full offset, linear spacing
    reset()
    o = cube_at()
    out = btk.DuplicateLinear.duplicate_linear(
        o, 4, translate=(8, 0, 0), calculation_mode="linear"
    )
    copies = out[o]
    check("linear makes 4 copies", len(copies) == 4)
    xs = sorted(c.matrix_world.translation.x for c in copies)
    expect = [2.0, 4.0, 6.0, 8.0]  # x=(i+1)/total — first copy is already offset
    check(
        "linear positions ramp to the full offset",
        all(abs(a - b) < 1e-4 for a, b in zip(xs, expect)),
        f"{[round(x, 2) for x in xs]}",
    )

    # ---- linear instance vs copy
    check("linear instance shares data", all(c.data is o.data for c in copies))
    reset()
    o = cube_at()
    out = btk.DuplicateLinear.duplicate_linear(
        o, 2, translate=(4, 0, 0), calculation_mode="linear", instance=False
    )
    check("linear copy makes unique data", all(c.data is not o.data for c in out[o]))

    # ---- linear rotate orbits about the pivot (world): a copy at full 180° about world Z
    reset()
    o = cube_at(x=2.0)
    out = btk.DuplicateLinear.duplicate_linear(
        o, 1, rotate=(0, 0, 180), pivot="world", calculation_mode="linear"
    )
    c = out[o][0]
    t = c.matrix_world.translation
    check(
        "linear 180-deg world orbit lands at -x",
        abs(t.x + 2.0) < 1e-4 and abs(t.y) < 1e-4,
        f"({t.x:.2f},{t.y:.2f})",
    )

    # ---- linear scale ramp (end copy = full scale factor)
    reset()
    o = cube_at()
    out = btk.DuplicateLinear.duplicate_linear(
        o, 2, scale=(2, 2, 2), calculation_mode="linear"
    )
    s_last = out[o][-1].matrix_world.to_scale()
    check(
        "linear scale ramps to the full factor",
        abs(s_last.x - 2.0) < 1e-3,
        f"{s_last.x:.3f}",
    )

    # ---- radial: the source is the first of N positions (full revolution: 0/90/180/270)
    def bearing(ob):
        p = ob.matrix_world.translation
        return (math.degrees(math.atan2(p.y, p.x)) + 360) % 360

    reset()
    o = cube_at(x=3.0)
    name = o.name
    out = btk.DuplicateRadial.duplicate_radial(o, 4, rotate_axis="z", pivot="world")
    copies = out[name]
    check("radial makes the other 3 positions", len(copies) == 3, f"n={len(copies)}")
    check("radial keeps the source", bpy.data.objects.get(name) is o)
    check(
        "radial source stands on the first position",
        (o.matrix_world.translation - Vector((3.0, 0.0, 0.0))).length < 1e-4,
    )
    angles = sorted(bearing(c) for c in [o, *copies])
    check(
        "radial full revolution spaces 90 deg",
        all(abs(a - b) < 1e-3 for a, b in zip(angles, [0.0, 90.0, 180.0, 270.0])),
        f"{[round(a, 1) for a in angles]}",
    )
    radii = [c.matrix_world.translation.length for c in [o, *copies]]
    check("radial keeps the orbit radius", all(abs(r - 3.0) < 1e-4 for r in radii))
    check(
        "radial groups the copies, not the source, under an Empty",
        o.parent is None and all(c.parent and c.parent.type == "EMPTY" for c in copies),
    )

    # ---- radial: and is not written where it stands there already
    reset()
    o = cube_at(x=3.0)
    o.rotation_euler = (0.3, 0.2, 0.7)
    bpy.context.view_layer.update()
    was = tuple(o.rotation_euler)
    btk.DuplicateRadial.duplicate_radial(o, 4, rotate_axis="z", pivot="world")
    check("radial leaves the source's channels as they are", tuple(o.rotation_euler) == was, f"{was} {tuple(o.rotation_euler)}")

    # ---- radial: a start angle past the source's place takes the source there
    reset()
    o = cube_at(x=3.0)
    out = btk.DuplicateRadial.duplicate_radial(
        o, 2, start_angle=90, end_angle=180, rotate_axis="z", pivot="world"
    )
    check(
        "radial source moves to the first position",
        abs(bearing(o) - 90.0) < 1e-3 and abs(bearing(out[o.name][0]) - 180.0) < 1e-3,
        f"{bearing(o):.1f} {[round(bearing(c), 1) for c in out[o.name]]}",
    )

    # ---- radial: a source that something holds stays, and a copy takes the first position too
    def keyed(o):
        o.keyframe_insert("location", frame=1)
        return o

    def driven(o):
        o.driver_add("rotation_euler", 2).driver.expression = "0"
        return o

    def constrained(o):
        o.constraints.new("COPY_LOCATION").target = cube_at(x=3.0)
        return o

    def locked(o):
        o.lock_location[0] = True
        return o

    for held in (keyed, driven, constrained, locked, linked):
        reset()
        o = cube_at(x=3.0)
        o.name = "source"
        o = held(o)
        bpy.context.view_layer.update()
        out = {}
        said = tried(lambda: out.update(
            btk.DuplicateRadial.duplicate_radial(o, 4, start_angle=90, rotate_axis="z", pivot="world")))
        bpy.context.view_layer.update()
        got = sorted(round(bearing(c)) % 360 for c in out.get("source", ()))
        check(f"radial: a {held.__name__} source stays, every position has a copy",
              round(bearing(o)) % 360 == 0 and got == [0, 90, 180, 270], f"{bearing(o)} {got}")
        check(f"radial: a {held.__name__} source is named", "source is not moved" in said and "raised" not in said, said)

    # ---- radial: the letters run outward from the source
    reset()
    o = cube_at(x=3.0)
    copies = btk.DuplicateRadial.duplicate_radial(o, 6, rotate_axis="z", pivot="world")[o.name]
    away = {c.name[-1]: round((c.matrix_world.translation - o.matrix_world.translation).length, 3) for c in copies}
    check("radial: the letters run outward from the source",
          [away.get(letter) for letter in "ABCDE"] == sorted(away.values()), away)

    # ---- radial arc (not full revolution) keeps both endpoints: 0/90/180
    reset()
    o = cube_at(x=3.0)
    name = o.name
    out = btk.DuplicateRadial.duplicate_radial(
        o, 3, end_angle=180, rotate_axis="z", pivot="world"
    )
    angles = sorted(bearing(c) for c in [o, *out[name]])
    check(
        "radial arc keeps endpoints (0/90/180)",
        all(abs(a - b) < 1e-3 for a, b in zip(angles, [0.0, 90.0, 180.0])),
        f"{[round(a, 1) for a in angles]}",
    )

    # ---- radial combine joins the copies into one mesh; the source stays apart
    reset()
    o = cube_at(x=3.0)
    name = o.name
    out = btk.DuplicateRadial.duplicate_radial(
        o, 4, rotate_axis="z", pivot="world", combine=True
    )
    res = out[name]
    check(
        "radial combine yields one mesh of the 3 copies",
        len(res) == 1 and len(res[0].data.polygons) == 18,
        f"n={len(res)} f={len(res[0].data.polygons) if res else 0}",
    )
    check("radial combine keeps the source", bpy.data.objects.get(name) is o)

    # ---- grid: 2x2x1 -> 3 copies (origin cell = the source), correct steps
    reset()
    o = cube_at(size=2.0)  # bbox 2 units; spacing 1 -> step 3
    out = btk.DuplicateGrid.duplicate_grid(o, dimensions=(2, 2, 1), spacing=1.0)
    copies = out[o]
    check("grid 2x2x1 makes 3 copies", len(copies) == 3, f"n={len(copies)}")
    locs = sorted(
        (round(c.matrix_world.translation.x, 3), round(c.matrix_world.translation.y, 3))
        for c in copies
    )
    check(
        "grid steps = bbox+spacing",
        locs == [(0.0, 3.0), (3.0, 0.0), (3.0, 3.0)],
        f"{locs}",
    )
    check(
        "grid copies grouped under an Empty",
        all(c.parent and c.parent.type == "EMPTY" for c in copies),
    )
    check("grid instance mode shares data", all(c.data is o.data for c in copies))

    # ---- grid per-axis spacing tuple (sx, sy, sz) sets the gap independently
    reset()
    o = cube_at(size=2.0)  # bbox 2 units
    out = btk.DuplicateGrid.duplicate_grid(
        o, dimensions=(2, 2, 1), spacing=(1.0, 3.0, 0.0)
    )
    locs = sorted(
        (round(c.matrix_world.translation.x, 3), round(c.matrix_world.translation.y, 3))
        for c in out[o]
    )
    # X step = bbox(2) + 1 = 3 ; Y step = bbox(2) + 3 = 5
    check(
        "grid per-axis spacing",
        locs == [(0.0, 5.0), (3.0, 0.0), (3.0, 5.0)],
        f"{locs}",
    )
    check(
        "grid scalar spacing == uniform tuple",
        btk.DuplicateGrid._normalize_spacing(2) == (2.0, 2.0, 2.0)
        and btk.DuplicateGrid._normalize_spacing((1, 2, 3)) == (1.0, 2.0, 3.0),
    )

    # ---- grid negative dimension lays out the other way
    reset()
    o = cube_at(size=2.0)
    out = btk.DuplicateGrid.duplicate_grid(o, dimensions=(-2, 1, 1), spacing=0.0)
    xs = [round(c.matrix_world.translation.x, 3) for c in out[o]]
    check("grid negative count goes -X", xs == [-2.0], f"{xs}")

    # ---- grid combine joins
    reset()
    o = cube_at(size=2.0)
    out = btk.DuplicateGrid.duplicate_grid(o, dimensions=(3, 1, 1), mode="combine")
    res = out[o]
    check(
        "grid combine joins 2 copies into one mesh",
        len(res) == 1 and len(res[0].data.polygons) == 12,
        f"f={len(res[0].data.polygons) if res else 0}",
    )

    # ---- grid "copy" mode: the source is the first cell here too
    reset()
    o = cube_at(size=2.0)
    out = btk.DuplicateGrid.duplicate_grid(o, dimensions=(2, 1, 1), mode="copy")
    xs = [round(c.matrix_world.translation.x, 3) for c in out[o]]
    check(
        "grid copy mode leaves the source's cell to the source",
        xs == [2.0] and out[o][0].data is not o.data,
        f"{xs}",
    )

    # ---- grid 1x1x1 is the source alone: nothing is made
    reset()
    o = cube_at()
    before = len(bpy.data.objects)
    out = btk.DuplicateGrid.duplicate_grid(o, dimensions=(1, 1, 1), mode="combine")
    check(
        "grid 1x1x1 makes nothing",
        out[o] == [] and len(bpy.data.objects) == before,
        f"{out[o]} {len(bpy.data.objects)}",
    )

    # ---- grid cap guards runaway counts
    reset()
    o = cube_at()
    try:
        btk.DuplicateGrid.duplicate_grid(o, dimensions=(100, 100, 100))
        check("grid cap raises", False)
    except ValueError:
        check("grid cap raises", True)

    # ---- a copy has no animation: its source's would put it back on its source
    reset()
    o = cube_at()
    for frame in (1, 10):
        o.keyframe_insert("location", frame=frame)
    for label, tool in (
        ("linear", lambda: btk.DuplicateLinear.duplicate_linear(o, 2, translate=(8, 0, 0))[o]),
        ("radial", lambda: btk.DuplicateRadial.duplicate_radial(o, 3)[o.name]),
        ("grid", lambda: btk.DuplicateGrid.duplicate_grid(o, dimensions=(2, 1, 1))[o]),
    ):
        copies = tool()
        bpy.context.view_layer.update()
        was = [c.matrix_world.copy() for c in copies]
        for frame in (5, 1):
            bpy.context.scene.frame_set(frame)
        check(f"{label}: copies of a keyed object stay where they were put as time goes on",
              copies and [c.matrix_world for c in copies] == was)

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(
    f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})"
)
