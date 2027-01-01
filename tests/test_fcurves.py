"""blendertk Fcurves headless test: an action's curves read and written from core_utils alone,
and the same methods under the names they had on AnimUtils and on the package.
Run: blender --background --factory-startup --python blendertk/tests/test_fcurves.py
"""
import copy, dataclasses, gzip, json, math, sys, os, tempfile, traceback, types

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

try:
    import bpy
    import numpy as np
    import pythontk as ptk
    import blendertk as btk
    from blendertk.core_utils.fcurves import Fcurves

    ANIM = "blendertk.anim_utils._anim_utils"
    PUBLIC = ("get_fcurves", "remove_fcurve", "get_key_curves", "land_key_curve", "set_key_curves")

    def keyed(name, values):
        o = bpy.data.objects.new(name, None)
        bpy.context.collection.objects.link(o)
        for f, v in enumerate(values, start=1):
            o.location.x = v
            o.keyframe_insert("location", index=0, frame=f)
        return o

    # ---- the module works with nothing above it loaded ----
    one, two = keyed("One", [0.0, 5.0, 10.0]), keyed("Two", [1.0, 1.0, 1.0])
    source, target = Fcurves.get_fcurves([one, two])
    check("an fcurve passed in comes straight back", Fcurves.get_fcurves([source]) == [source])
    curve = Fcurves.get_key_curves([source])[0]
    said = lambda fc: {k: Fcurves.get_key_curves([fc])[0].to_dict()[k] for k in ("times", "values", "in", "out")}
    check("a written curve reads back as it was",
          Fcurves.set_key_curves({target: curve}) == []
          and said(target) == said(source), (said(target), said(source)))
    # Bug, fixed 2026-12-25: single precision made a key on a slope two handles of no one line,
    # which part as a person drags either.
    kinds = [(key.handle_left_type, key.handle_right_type) for key in target.keyframe_points]
    check("and its smooth keys stay smooth as a handle is dragged", kinds == [("ALIGNED", "ALIGNED")] * 3, kinds)

    # Bug, fixed 2026-12-25: an update moves a curve's points (every one, measured in Blender 5.1), and
    # the smooth kind was written to where they had been: now and then a key stayed free, on any curve.
    class Points(list):
        def add(self, count):
            self.extend(types.SimpleNamespace() for _ in range(count))

    class Moves:
        """An fcurve whose points move on an update, what is held of them before left behind."""

        def __init__(self):
            self.keyframe_points, self.modifiers = Points(), []

        def update(self):
            self.keyframe_points = Points(map(copy.copy, self.keyframe_points))

        def evaluate(self, _frame):
            return math.nan

    moves = Moves()
    Fcurves.set_key_curves({moves: curve})
    kinds = [(key.handle_left_type, key.handle_right_type) for key in moves.keyframe_points]
    check("each smooth key, wherever an update put it", kinds == [("ALIGNED", "ALIGNED")] * 3, kinds)
    target.keyframe_points.clear()
    Fcurves.land_key_curve(target, curve)
    plays = [round(target.evaluate(f / 4), 5) for f in range(4, 13)]
    check("a landed curve plays the same", plays == [round(source.evaluate(f / 4), 5) for f in range(4, 13)], plays)
    # Bug, fixed 2026-12-27: Blender takes a Cycles modifier ahead of every other alone, so a curve
    # that had another raised where it was to repeat.
    limits, wave = target.modifiers.new("LIMITS"), target.modifiers.new("GENERATOR")
    limits.name, limits.use_max_y, limits.max_y = "Held", True, 1.25
    wave.poly_order = 2
    wave.coefficients, wave.mute = (0.0, 1.0, 0.5), True
    envelope = target.modifiers.new("ENVELOPE")
    envelope.mute, point = True, envelope.control_points.add(4.0)
    point.min, point.max = -0.5, 0.75
    Fcurves.land_key_curve(target, dataclasses.replace(curve, post_infinity="cycle"))
    kept = [(mod.type, mod.mute) for mod in target.modifiers]
    check("a curve that repeats keeps its other modifiers, after the one that repeats it", kept == [("CYCLES", False), ("LIMITS", False), ("GENERATOR", True), ("ENVELOPE", True)], kept)
    held, waved, shaped = list(target.modifiers)[1:] if len(kept) == 4 else (limits, wave, envelope)
    said = (held.name, held.use_max_y, held.max_y, tuple(waved.coefficients), [(p.frame, p.min, p.max) for p in shaped.control_points])
    check("each as it was set", said == ("Held", True, 1.25, (0.0, 1.0, 0.5), [(4.0, -0.5, 0.75)]), said)
    for mod in list(target.modifiers):
        target.modifiers.remove(mod)
    # Bug, fixed 2026-12-29: what took a curve's keys to other values left the ends it is held between.
    was = [target.evaluate(f / 4) for f in range(4, 13)]
    Fcurves.hold_between(target, 0.5, 1.25)
    held = [target.evaluate(f / 4) for f in range(4, 13)]
    check("the curve is held to begin with", held != was)
    Fcurves.map_values(target, -2.0, 1.0)
    plays, ends = [target.evaluate(f / 4) for f in range(4, 13)], Fcurves.held_between(target)
    check("a curve taken to other values is held between those its ends are", max(abs(now - (1.0 - 2.0 * then)) for now, then in zip(plays, held)) < 1e-5, (plays, held))
    check("... the least now the most", (ends[1], ends[2]) == (-1.5, 0.0), ends[1:])
    Fcurves.map_values(target, -0.5, 0.5)
    target.modifiers.remove(target.modifiers[0])
    Fcurves.hold_between(target, None, 1.25)
    Fcurves.map_values(target, -1.0)
    check("a side with no end has none the other way round", Fcurves.held_between(target)[1:] == (-1.25, None), Fcurves.held_between(target)[1:])
    Fcurves.map_values(target, -1.0)
    Fcurves.cycles_of(target).mode_after = "REPEAT"
    Fcurves.cycles_of(target).mode_before = "MIRROR"
    kept = [(mod.type, getattr(mod, "max_y", None)) for mod in target.modifiers]
    check("a curve that is held can be made to repeat, held as it was", kept == [("CYCLES", None), ("LIMITS", 1.25)], kept)
    for mod in list(target.modifiers):
        target.modifiers.remove(mod)
    action, slot = btk.CoreUtils._animating(two.animation_data)
    # ---- Maya's curves, as Maya 2025 plays them ----
    # Bug, fixed 2026-12-30: one weighted handle longer than its span bent the curve another way, a curve went on past
    # its ends by a direction single precision had lost, one key alone went on along its handle, and two keys Blender
    # makes one of stopped the landing. (Kept for good: Blender holds a handle no nearer its key than a thousandth of a
    # frame, so what an upright one bends plays up to half of that aside; and at a jump back it gives the other end.)
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_curve_law_measured.json.gz"), "rt", encoding="utf-8") as packed:
        measured = json.load(packed)
    off, asked = [], 0
    for unit, (scene, rows) in measured.items():
        with tempfile.TemporaryDirectory() as home:
            path = os.path.join(home, "curves.ma")
            with open(path, "w", encoding="utf-8") as file:
                file.write(scene)
            values = ptk.MaEval(ptk.MaText.load(path))
        for name, (at, *gives) in rows.items():
            node = values.scene.find(name)[0]
            told = values.key_curve(node, values.fps if node.is_time_curve else 1.0)
            if not gives or any(b - a < 0.011 for a, b in zip(told.times(), told.times()[1:])):
                continue  # its tangents alone; keys Blender makes one of
            Fcurves.land_key_curve(target, told)
            at, want = np.array(at), np.array(gives[0])
            aside = np.maximum(5e-4, 2.0**-21 * np.abs(at))
            near = 2e-6 * max([1.0, *(abs(v) for key in told.keys for v in (key.value, key.in_handle[1], key.out_handle[1]))])
            near = near + np.max([np.abs(told.values_at(at + s * aside) - told.values_at(at)) for s in (-1.0, -0.5, 0.5, 1.0)], axis=0)
            for key, way, on in ((told.keys[0], told.pre_infinity, at < told.keys[0].time), (told.keys[-1], told.post_infinity, at > told.keys[-1].time)):
                if way == "linear" and len(told.keys) > 1:  # as finely as the end of its handle is held, so far on
                    slope = abs(float(told.values_at([key.time + 1.0 if key is told.keys[-1] else key.time - 1.0])[0]) - key.value)
                    long = max((told.keys[-1].time - told.keys[-2].time if key is told.keys[-1] else told.keys[1].time - key.time) / 3.0, 0.01 * abs(key.time))
                    near = near + on * np.abs(at - key.time) * 2.0**-23 * (abs(key.value) + slope * (abs(key.time) + long)) / long
            far = np.abs([target.evaluate(x) for x in at] - want) - near
            far[told._seams(at)] = 0.0
            asked += len(at)
            off += [(unit, name, node.type, at[i], target.evaluate(at[i]), want[i], near[i]) for i in [int(np.argmax(far))] if far[i] > 0.0]
    check(f"a curve of Maya's plays in Blender as it does there ({asked} values)", asked > 9000 and not off, (len(off), off[:12]))
    for mod in list(target.modifiers):
        target.modifiers.remove(mod)

    # ---- a switch and a choice, which Blender plays from key to key ----
    told = bpy.data.objects.new("Told", None)
    told["on"], told["pick"], told["share"] = False, 0, 0.0
    told.id_properties_ui("pick").update(items=[(word, word, "", number) for number, word in enumerate(("none", "left", "right"))])
    bag = btk.CoreUtils.bag_of(told)
    slopes = {"on": ((1, 0), (9, 1), (24, 0)), "pick": ((1, 0), (12, 2), (23, 1)), "share": ((1, 0), (9, 1), (24, 0))}
    for name, keys in slopes.items():
        for how in ("linear", "bezier"):
            set_as = ptk.KeyCurve([ptk.CurveKey(time, float(value), (-1.0, 0.0), (1.0, 0.0), how) for time, value in keys], weighted=False)
            made = bag.fcurves.new(f'["{name}"]')
            Fcurves.land_key_curve(made, set_as)
            Fcurves.flag_key_curve(made, told, set_as.values_at)
            want = set_as.values_at(range(1, 25)) if name == "share" else set_as.rounded(set_as.values_at(range(1, 25)))
            plays = [made.evaluate(frame) for frame in range(1, 25)]
            check(f"{name}, on a {how} slope, plays as the slope does", np.abs(want - plays).max() < 1e-6, (list(want), plays))
            back = Fcurves.get_key_curves([made])[0]
            check(f"{name}, on a {how} slope, reads as it was set", [(key.time, key.value, key.interpolation) for key in back.keys] == [(key.time, key.value, how) for key in set_as.keys], back)
            Fcurves.set_key_curves({made: back})
            check(f"{name}, on a {how} slope, set again plays the same", [made.evaluate(frame) for frame in range(1, 25)] == plays)
            for key in [key for key in made.keyframe_points if key.type == "GENERATED"][::-1]:
                made.keyframe_points.remove(key)
            kinds = {key.interpolation for key in Fcurves.get_key_curves([made])[0].keys[:-1]}
            check(f"{name}, on a {how} slope of a person's own, reads as Blender plays it", kinds == {how if name == "share" else "step"}, kinds)
            bag.fcurves.remove(made)

    check("a curve is removed once", (Fcurves.remove_fcurve(action, slot, target), Fcurves.get_fcurves([two])) == (True, []))
    Fcurves._release_emptied([two], [(action, slot)])
    check("an object left without a curve is not animated", two.animation_data is None)
    flat = {name: getattr(btk, name) for name in PUBLIC}
    check("none of it, nor the flat names, loads anim_utils", ANIM not in sys.modules)

    # ---- one definition, under every name it had ----
    for name in PUBLIC:
        check(f"{name} is one function on the package, AnimUtils and Fcurves",
              flat[name] is getattr(btk.AnimUtils, name) is getattr(Fcurves, name))
    twice = set(PUBLIC) & set(btk._RESOLVER.flat_collisions)
    check("none of them has a second owner on the package", not twice, twice)

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})")
