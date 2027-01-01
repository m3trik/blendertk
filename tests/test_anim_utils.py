"""blendertk.anim_utils._anim_utils.AnimUtils -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_anim_utils.py

The primitives other suites lean on through feature tests get their own
checks here (one test file per module).
"""

import logging
import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [
    HERE,
    os.path.dirname(HERE),
    os.path.join(os.path.dirname(os.path.dirname(HERE)), "pythontk"),
]

lines = []
passed = 0


def check(name, cond, detail=""):
    global passed
    ok = bool(cond)
    passed += ok
    lines.append(
        ("OK   " if ok else "FAIL ")
        + name
        + ((" | " + detail) if detail and not ok else "")
    )


try:
    import bpy
    from scene_states import linked as from_library, put_away
    from blendertk.anim_utils._anim_utils import AnimUtils

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection

    def empty(name, loc=(0, 0, 0)):
        o = bpy.data.objects.new(name, None)
        o.location = loc
        coll.objects.link(o)
        return o

    # ---- evaluable_override: a hidden object with KEYED visibility is not
    # evaluated by the depsgraph, so its matrix_world freezes at the last frame
    # it was seen; inside the scope it moves with its keys, and the hide state
    # is back afterwards.
    mover = empty("mover")
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        mover.location = loc
        mover.keyframe_insert("location", frame=f)
    mover.hide_viewport = True
    mover.keyframe_insert("hide_viewport", frame=1)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(10)
    bpy.context.view_layer.update()
    frozen = tuple(mover.matrix_world.translation)
    check(
        "precondition: a hide-keyed object freezes (Blender does not evaluate it)",
        abs(frozen[0] - 5.0) > 1e-3,
        f"frozen={frozen}",
    )
    bpy.context.scene.frame_set(1)
    with AnimUtils.evaluable_override([mover]):
        bpy.context.scene.frame_set(10)
        moved = tuple(mover.matrix_world.translation)
    check(
        "evaluable_override: the object evaluates at another frame",
        abs(moved[0] - 5.0) < 1e-4,
        f"moved={moved}",
    )
    check(
        "evaluable_override: hide keys are unmuted and the flag restored on exit",
        all(
            not fc.mute
            for fc in AnimUtils.get_fcurves(mover)
            if fc.data_path == "hide_viewport"
        )
        and mover.hide_viewport is True,
        f"hide_viewport={mover.hide_viewport}",
    )

    # So is one that an NLA strip plays, with no action over it.
    stripped = empty("stripped_hide")
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        stripped.location = loc
        stripped.keyframe_insert("location", frame=f)
    stripped.hide_viewport = True
    stripped.keyframe_insert("hide_viewport", frame=1)
    strip = stripped.animation_data.nla_tracks.new().strips.new("hide", 1, stripped.animation_data.action)
    stripped.animation_data.action = None
    bpy.context.scene.frame_set(1)
    with AnimUtils.evaluable_override([stripped]):
        bpy.context.scene.frame_set(10)
        moved = tuple(stripped.matrix_world.translation)
    hide_keys = [fc for fc in AnimUtils._slot_fcurves(strip.action, strip.action_slot) if fc.data_path == "hide_viewport"]
    check(
        "evaluable_override: an object a strip hides evaluates too, its keys back on exit",
        abs(moved[0] - 5.0) < 1e-4 and hide_keys and not hide_keys[0].mute and stripped.hide_viewport is True,
        f"moved={moved} hidden={stripped.hide_viewport}",
    )

    # A DRIVEN hide flag is written back at each frame as a keyed one is.
    driven = empty("driven_hide")
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        driven.location = loc
        driven.keyframe_insert("location", frame=f)
    hide_fc = driven.driver_add("hide_viewport")
    hide_fc.driver.expression = "1"
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    with AnimUtils.evaluable_override([driven]):
        bpy.context.scene.frame_set(10)
        moved = tuple(driven.matrix_world.translation)
    bpy.context.view_layer.update()
    check(
        "evaluable_override: an object a driver hides evaluates too, its driver back on exit",
        abs(moved[0] - 5.0) < 1e-4 and not hide_fc.mute and driven.hide_viewport is True,
        f"moved={moved} mute={hide_fc.mute} hidden={driven.hide_viewport}",
    )

    # ---- the removed "unbake" optimize level (renamed "extremes" 2026-09-02;
    # resolved with a notice until 0.23.0) is an unknown level now: refused by
    # name like any other, never standing in for "extremes" (mirror of mayatk).
    for _call in (AnimUtils.normalize_optimize_level, AnimUtils.resolve_optimize_level):
        try:
            _call("  Unbake ")
            _refusal = None
        except ValueError as e:
            _refusal = str(e)
        check(
            f"removed 'unbake' level: {_call.__name__} refuses it by name",
            _refusal is not None
            and "Unknown optimize level '  Unbake '" in _refusal
            and "extremes" in _refusal
            and "unbake" not in AnimUtils.OPTIMIZE_LEVELS,
            f"refusal={_refusal!r}",
        )
    check(
        "retired AnimUtils.unbake_keys alias stays removed (2026-09-21)",
        not hasattr(AnimUtils, "unbake_keys"),
    )

    # ---- a slotted action animates an ID only through its ASSIGNED slot.
    # Assigning an action whose one slot is already another object's leaves
    # the new holder with no slot, and Blender does not animate it -- but the
    # object-scoped readers took "no slot" as "every channelbag", so snap /
    # tie / optimize on the holder edited the OWNER's keys (measured
    # 2026-09-27: optimize counted a 4-curve action on two objects as 7).
    # Added: 2026-09-27
    import blendertk as btk

    owner = empty("slot_owner")
    for f, x in ((1.5, 0.0), (10, 2.0)):
        owner.location = (x, 0, 0)
        owner.keyframe_insert("location", index=0, frame=f)
    shared = owner.animation_data.action
    holder = empty("slotless_holder")
    holder.animation_data_create()
    holder.animation_data.action = shared
    check(
        "precondition: the second holder gets no slot",
        holder.animation_data.action_slot is None,
        f"slot={holder.animation_data.action_slot}",
    )
    bpy.context.scene.frame_set(10)
    check(
        "precondition: Blender does not animate a slotless holder",
        abs(holder.location[0]) < 1e-6 and abs(owner.location[0] - 2.0) < 1e-6,
        f"holder={tuple(holder.location)} owner={tuple(owner.location)}",
    )
    check(
        "get_fcurves: a slotless holder has no fcurves",
        AnimUtils.get_fcurves([holder]) == [],
        f"{[fc.data_path for fc in AnimUtils.get_fcurves([holder])]}",
    )
    check(
        "get_animated_extent: a slotless holder has no animated extent",
        AnimUtils.get_animated_extent([holder]) is None,
        f"{AnimUtils.get_animated_extent([holder])}",
    )
    check(
        "get_animation_info: a slotless holder is not reported",
        AnimUtils.get_animation_info([holder]) == [],
        f"{AnimUtils.get_animation_info([holder])}",
    )
    snapped = AnimUtils.snap_keys([holder])
    btk.scale_keys([holder], factor=2.0)
    AnimUtils.tie_keyframes([holder], frame_range=(0, 20))
    check(
        "snap / scale / tie through a slotless holder leave the owner's keys alone",
        snapped == 0
        and AnimUtils.key_times(AnimUtils.get_fcurves([owner])[0]) == [1.5, 10.0],
        f"snapped={snapped} "
        f"owner={AnimUtils.key_times(AnimUtils.get_fcurves([owner])[0])}",
    )

    # ---- remove_fcurve (public, slot-aware): True when it removed the curve,
    # False when it was not there.
    gone = empty("remove_fcurve_case")
    gone.keyframe_insert("location", index=0, frame=1)
    fc = AnimUtils.get_fcurves([gone])[0]
    data = gone.animation_data
    first = AnimUtils.remove_fcurve(data.action, getattr(data, "action_slot", None), fc)
    check(
        "remove_fcurve removes a keyed curve, and reports it",
        first is True and AnimUtils.get_fcurves([gone]) == [],
        f"first={first} left={len(AnimUtils.get_fcurves([gone]))}",
    )

    # ---- two objects on ONE slot are one set of curves: a per-object pass
    # visited them twice (optimize's stats doubled; a lossy level would thin
    # the same curve twice). Added: 2026-09-27
    twin = empty("slot_twin")
    twin.animation_data_create()
    twin.animation_data.action = shared
    twin.animation_data.action_slot = owner.animation_data.action_slot
    stats = AnimUtils.optimize_keys(
        [owner, twin], remove_static_curves=False, remove_flat_keys=False
    )
    check(
        "optimize_keys: a slot shared by two objects is counted once",
        stats["curves_before"] == 1 and stats["keys_before"] == 2,
        f"{stats}",
    )

    # ---- replay_visibility: the ONE landing every carrier's visibility takes
    # (the bridge manifest, an FBX's own Visibility curves, a USD stage): both
    # hide channels, stepped, a falsy value hiding -- Maya/FBX values pass
    # straight through. Added: 2026-10-17
    blink = empty("replay_blink")
    written = AnimUtils.replay_visibility(
        blink, [(1, 1.0), (5, 0.0), (9, 1)], frame_offset=1.0
    )
    curves = {
        fc.data_path: fc
        for fc in AnimUtils.get_fcurves([blink])
        if fc.data_path in ("hide_viewport", "hide_render")
    }
    check(
        "replay_visibility: every key on both hide channels, offset, stepped",
        written == 3
        and sorted(curves) == ["hide_render", "hide_viewport"]
        and all(
            [(k.co.x, k.co.y, k.interpolation) for k in fc.keyframe_points]
            == [(2.0, 0.0, "CONSTANT"), (6.0, 1.0, "CONSTANT"), (10.0, 0.0, "CONSTANT")]
            for fc in curves.values()
        ),
        f"written={written} "
        + str(
            {
                p: [(k.co.x, k.co.y, k.interpolation) for k in fc.keyframe_points]
                for p, fc in curves.items()
            }
        ),
    )
    check(
        "replay_visibility: no keys, no curve",
        AnimUtils.replay_visibility(empty("replay_none"), []) == 0
        and not AnimUtils.get_fcurves([bpy.data.objects["replay_none"]]),
    )

    # ---- scene_reads_time: a scene nothing reads time in crosses as a still --------
    # A send's bake keyed every bone of an armature with no animation (an unkeyed
    # skinned rig came back to Maya with 90 curves on its 10 joints).
    def _time_scene(build):
        """A fresh empty scene holding two cubes, after *build(a, b)*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        _a = bpy.context.active_object
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        _b = bpy.context.active_object
        build(_a, _b)
        bpy.context.scene.frame_set(7)

    def _constrain(a, b):
        b.constraints.new("COPY_LOCATION").target = a

    def _unkeyed_rig(a, b):
        bpy.ops.object.armature_add()
        _rig = bpy.context.active_object
        a.parent = _rig
        a.modifiers.new("Armature", "ARMATURE").object = _rig

    def _drive_from_a(a, b):
        _driver = b.driver_add("location", 2).driver
        _driver.type = "AVERAGE"
        _var = _driver.variables.new()
        _var.targets[0].id = a
        _var.targets[0].data_path = "location.x"

    def _key(a, b):
        for _frame, _x in ((1, 0.0), (20, 5.0)):
            a.location.x = _x
            a.keyframe_insert("location", frame=_frame)

    def _drive_from_frame(a, b):
        b.driver_add("location", 2).driver.expression = "frame * 0.1"

    _time_cases = (
        ("two still objects", lambda a, b: None, False),
        ("a constraint alone", _constrain, False),
        ("a skinned armature with no key", _unkeyed_rig, False),
        ("a driver between two properties", _drive_from_a, False),
        ("a keyed channel", _key, True),
        ("a driver that reads the frame", _drive_from_frame, True),
    )
    _wrong = []
    for _label, _build, _want in _time_cases:
        _time_scene(_build)
        _got = btk.CoreUtils.scene_reads_time()
        if _got is not _want or bpy.context.scene.frame_current != 7:
            _wrong.append(f"{_label}: {_got}, frame {bpy.context.scene.frame_current}")
    check(
        "scene_reads_time: tells a still scene from a moving one, and leaves the frame where it was",
        not _wrong,
        "; ".join(_wrong),
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- an object in an excluded collection is baked as the rest is
    bpy.ops.wm.read_factory_settings(use_empty=True)
    goal, held = bpy.data.objects.new("goal", None), bpy.data.objects.new("held", None)
    for each in (goal, held):
        bpy.context.scene.collection.objects.link(each)
    for frame, x in ((1, 0.0), (5, 4.0)):
        goal.location.x = x
        goal.keyframe_insert("location", index=0, frame=frame)
    held.constraints.new("COPY_LOCATION").target = goal
    put_away(held)
    try:
        btk.AnimUtils.bake_keys([held], frame_range=(1, 5), clear_constraints=True)
        curve = next(c for c in btk.CoreUtils.animating_fcurves(held) if (c.data_path, c.array_index) == ("location", 0))
        got = [round(curve.evaluate(f), 3) for f in (1, 5)]
    except Exception as e:
        got = f"raised {type(e).__name__}: {e}"
    check("bake_keys: an object in an excluded collection", got == [0.0, 4.0], got)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- keys of one value are a hold only where the curve holds between them.
    # The optimizer read the keys' VALUES alone (mirror of mayatk's). With AUTO,
    # FREE or ALIGNED handles, or an ELASTIC easing, two equal keys swing between
    # them, and dropping such a run's keys flattened it; and a run's two ends kept
    # handles made for a neighbor a frame away, which then swung the whole hold
    # (measured: 0.6 on SWING, 6.2 on BAKE, whose highest key is 5). A curve that
    # swings between equal keys, runs on past them along a slope, or carries a
    # noise modifier was deleted as static. Added: 2026-12-23
    SWING = ((0, 8), (5, 0), (8, 0), (12, 0), (16, -3), (20, 5))
    BAKE = (
        [(t, t * 0.5) for t in range(11)]
        + [(t, 5.0) for t in range(11, 61)]
        + [(60 + t, 5 - t * 0.5) for t in range(1, 11)]
    )
    # A hold with a bake's noise in it, between two moves of fifty frames.
    NOISY = (
        [(0, 0), (50, 10)]
        + [(t, 9.9999 + 0.0001 * (t % 3)) for t in range(51, 100)]
        + [(100, 10.0001), (150, 0)]
    )

    def keyed(keys, handle="AUTO_CLAMPED", mode="BEZIER", smoothing="CONT_ACCEL", solved=None):
        """``(object, fcurve)`` keyed so on X; *solved* places the handles as that
        type does before they become *handle*'s. The scene is in centimeters, what a
        tolerance of a length is in, so the numbers here are read against each other."""
        bpy.context.scene.unit_settings.scale_length = 0.01
        obj = bpy.data.objects.new("held", None)
        bpy.context.scene.collection.objects.link(obj)
        for at, value in keys:
            obj.location.x = value
            obj.keyframe_insert("location", index=0, frame=at)
        curve = AnimUtils.get_fcurves([obj])[0]
        curve.auto_smoothing = smoothing
        for kind in [solved, handle] if solved else [handle]:
            for key in curve.keyframe_points:
                key.interpolation = mode
                key.handle_left_type = key.handle_right_type = kind
            curve.update()
        return obj, curve

    def moved(obj, keys, call, pad=5):
        """``(how far *call* moved the object, the keys it left)``."""

        def played():
            out = []
            for at in range(int(keys[0][0]) - pad, int(keys[-1][0]) + pad + 1):
                bpy.context.scene.frame_set(at)
                out.append(obj.location.x)
            return out

        was = played()
        call(obj)
        off = max(abs(a - b) for a, b in zip(was, played()))
        curves = AnimUtils.get_fcurves([obj])
        return off, len(curves[0].keyframe_points) if curves else 0

    def optimize(obj):
        AnimUtils.optimize_keys([obj])

    def scoped(obj):
        AnimUtils.get_redundant_flat_keys([obj], remove=True, time_range=(5, 60))

    def cases(name, keys, left, shapes, near=1e-5, call=optimize):
        """Every shape of *shapes* ends with *left* keys and plays as it did."""
        wrong = []
        for shape in shapes:
            off, count = moved(keyed(keys, **shape)[0], keys, call)
            if off > near or count != left:
                wrong.append(f"{shape}: moved {off:.5f}, {count} keys")
        check(name, not wrong, "; ".join(wrong))

    both = ("CONT_ACCEL", "NONE")
    shaped = [dict(handle="AUTO", smoothing=s) for s in both] + [
        dict(handle=h, smoothing=s, solved="AUTO") for h in ("FREE", "ALIGNED") for s in both
    ]
    level = [dict(handle=h, smoothing=s) for h in ("AUTO_CLAMPED", "VECTOR") for s in both]
    easings = [
        dict(mode=m)
        for m in ("CONSTANT", "LINEAR", "SINE", "QUAD", "EXPO", "CIRC", "BACK", "BOUNCE")
    ]
    elastic = [dict(mode="ELASTIC")]
    cases("optimize_keys keeps a run the curve swings through", SWING, 6, shaped + elastic)
    cases("optimize_keys drops a run that holds", SWING, 5, level + easings)
    cases("optimize_keys leaves a bake's hold still", BAKE, 22, shaped + level + easings)
    cases("optimize_keys keeps the moves beside a noisy hold", NOISY, 4, shaped + level, near=1e-3)
    cases("a scoped flat pass asks the same", SWING, 6, shaped + elastic, call=scoped)
    cases("a scoped flat pass leaves a bake's hold still", BAKE, 22, shaped + level, call=scoped)
    cases(
        "simplify keeps the shape of what it thins",
        SWING,
        6,
        shaped,
        call=lambda o: AnimUtils.optimize_keys([o], simplify_keys=True),
    )
    cases(
        "simplify draws the line it thins a bake to",
        BAKE,
        4,
        shaped + level,
        near=2e-3,
        call=lambda o: AnimUtils.optimize_keys([o], simplify_keys=True),
    )

    # Each key was held to the line from the last key kept to the next one, and those
    # dropped since to nothing: an arc slow enough went 25 tolerances off it.
    ARC = [(t, 1e-5 * t * t) for t in range(401)]
    off, count = moved(
        keyed(ARC, mode="LINEAR")[0], ARC, lambda o: AnimUtils.simplify_curve([o], value_tolerance=1e-3)
    )
    check(
        "simplify_curve holds every key it drops to its tolerance",
        off <= 1.1e-3 and count < 40,
        f"moved {off:.5f}, {count} keys",
    )

    # One number drove Simplify and the flat pass, so thinning a capture meant calling
    # its small moves holds. Added: 2026-12-24
    SWAY = [(t, 10 * math.sin(t / 30)) for t in range(300)]
    TREMBLE = [(t, 0.02 * (t % 2)) for t in range(40)]
    for given, near in (({}, AnimUtils.SIMPLIFY_TOLERANCE), ({"simplify_tolerance": 0.1}, 0.1)):
        thin = lambda o, g=given: AnimUtils.optimize_keys([o], simplify_keys=True, **g)  # noqa: E731
        off, count = moved(keyed(SWAY, mode="LINEAR")[0], SWAY, thin)
        still = keyed(TREMBLE, mode="LINEAR")[0]
        thin(still)
        kept = len(AnimUtils.get_fcurves([still]))
        check(
            f"optimize_keys simplifies within {near}, and calls no small move static",
            0.1 * near < off <= 1.1 * near and count < 200 and kept == 1,
            f"moved {off:.5f}, {count} keys, {kept} curve(s) left of the small move",
        )
    RIPPLE = [(t, 0.2 * (t % 2) + max(0, t - 60)) for t in range(80)]
    left = {}
    for simplify in (False, True):
        off, left[simplify] = moved(
            keyed(RIPPLE, mode="LINEAR")[0],
            RIPPLE,
            lambda o, s=simplify: AnimUtils.optimize_keys([o], value_tolerance=0.5, simplify_keys=s),
        )
        check("a simplified curve stays within the flat tolerance", off <= 0.51, f"{off:.4f}")
    check(
        "a simplified curve spends what is left of the flat tolerance",
        left[True] <= left[False] < 40,
        str(left),
    )

    # A length's was in the scene's unit: 0.01 let a move in meters stray a centimeter,
    # and one in millimeters a hundredth of one. Added: 2026-12-24
    strays, counts = [], []
    for meters in (1.0, 0.01, 0.001):
        keys = [(t, 0.4 * math.sin(t / 30) / meters) for t in range(300)]  # 40 cm either way
        obj, _curve = keyed(keys, mode="LINEAR")
        bpy.context.scene.unit_settings.scale_length = meters
        off, count = moved(obj, keys, lambda o: AnimUtils.optimize_keys([o], simplify_keys=True))
        strays.append(off * meters * 100)
        counts.append(count)
    check(
        "a move is held to its tolerance in centimeters, whatever the scene's unit",
        all(1e-3 < off <= 1.05 * AnimUtils.SIMPLIFY_TOLERANCE for off in strays) and max(counts) - min(counts) <= 2,
        f"strayed {strays} cm, {counts} keys",
    )
    # What a bake rounds off is no move: a hold a few meters out loses its keys still.
    HELD = [(t, 7.3 + 4.8e-7 * (t % 3)) for t in range(60)] + [(80, 0.0)]
    obj, _curve = keyed(HELD, mode="LINEAR")
    bpy.context.scene.unit_settings.scale_length = 1.0
    _off, count = moved(obj, HELD, lambda o: AnimUtils.get_redundant_flat_keys([o], remove=True))
    check("a hold rounded to 32 bits is flat", count == 3, f"{count} keys")

    # Eased at both ends, three keys on a line stand on ONE cubic, which plays on
    # without the middle one; four stand on no one cubic, and each holds the shape.
    eased = [dict(), dict(handle="FREE", solved="AUTO_CLAMPED"), dict(handle="ALIGNED", solved="AUTO_CLAMPED")]
    for left, ramp in ((2, (0, 10, 20)), (4, (0, 10, 20, 30))):
        cases(
            f"simplify_curve: {len(ramp)} eased keys on a line",
            [(t, t) for t in ramp],
            left,
            eased,
            call=lambda o: AnimUtils.simplify_curve([o], value_tolerance=1e-3),
        )

    obj, curve = keyed(SWING, handle="AUTO")
    check(
        "get_redundant_flat_keys reports what it would remove",
        AnimUtils.get_redundant_flat_keys([obj]) == [],
        f"{AnimUtils.get_redundant_flat_keys([obj])}",
    )
    obj, curve = keyed([(t, 1.0) for t in (0, 10, 20, 30)])
    named = []
    for remove in (False, True):  # a look that removes nothing names nothing
        AnimUtils.get_redundant_flat_keys(
            [obj],
            remove=remove,
            on_delete=lambda fc, frames, r=remove: named.append((r, fc.data_path, list(frames))),
        )
    check(
        "get_redundant_flat_keys names the keys it removes to on_delete, as simplify_curve does",
        named == [(True, curve.data_path, [10.0, 20.0])],
        f"{named}",
    )
    obj, curve = keyed(SWING)
    optimize(obj)
    check(
        "optimize_keys leaves the handle types where nothing would move",
        {t for k in curve.keyframe_points for t in (k.handle_left_type, k.handle_right_type)}
        == {"AUTO_CLAMPED"},
    )

    def slope(curve, sides):
        """Free handles, sloped on the *sides* named ``(key, "left"/"right")``."""
        for key in curve.keyframe_points:
            key.handle_left_type = key.handle_right_type = "FREE"
        for i, side in sides:
            key, sign = curve.keyframe_points[i], -1 if side == "left" else 1
            setattr(key, f"handle_{side}", (key.co.x + sign * 5, key.co.y + sign * 3))
        curve.update()

    STILL = ((0, 0), (20, 0))
    wrong = []
    for name in ("swings", "runs on before", "runs on after", "noise", "elastic"):
        obj, curve = keyed(STILL, mode="ELASTIC" if name == "elastic" else "BEZIER")
        if name == "swings":
            slope(curve, ((0, "right"), (1, "left")))
        elif name.startswith("runs on"):
            slope(curve, ((0, "left"),) if name.endswith("before") else ((1, "right"),))
            curve.extrapolation = "LINEAR"
        elif name == "noise":
            noise = curve.modifiers.new("NOISE")
            noise.strength, noise.scale, noise.phase = 2.0, 5.0, 0.3
        off, count = moved(obj, STILL, optimize)
        if off > 1e-6 or count != 2:
            wrong.append(f"{name}: moved {off:.5f}, {count} keys")
    check("optimize_keys: a static curve plays one value", not wrong, "; ".join(wrong))
    wrong = []
    for name in ("level", "runs on level", "cycles"):
        obj, curve = keyed(STILL)
        if name == "runs on level":
            curve.extrapolation = "LINEAR"
        elif name == "cycles":
            curve.modifiers.new("CYCLES")
        off, count = moved(obj, STILL, optimize)
        if off > 1e-6 or count:
            wrong.append(f"{name}: moved {off:.5f}, {count} keys")
    check("optimize_keys still drops one that does", not wrong, "; ".join(wrong))
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- every pass keeps what the animation shows, on every frame and past the keys.
    # Fixed: 2026-12-24
    def shaped_to(curve, mode=None, handles=(), extrapolation="CONSTANT"):
        """*curve* with free handles at ``{(key, side): (frames, value)}`` from their keys."""
        for key in curve.keyframe_points:
            key.interpolation = mode or key.interpolation
            if handles:
                key.handle_left_type = key.handle_right_type = "FREE"
        for (i, side), (along, rise) in dict(handles).items():
            key = curve.keyframe_points[i]
            setattr(key, f"handle_{side}", (key.co.x + along, key.co.y + rise))
        curve.extrapolation = extrapolation
        curve.update()

    passes = {
        "static": lambda o: AnimUtils.optimize_keys([o], remove_flat_keys=False),
        "flat": lambda o: AnimUtils.get_redundant_flat_keys([o], value_tolerance=1e-3, remove=True),
        "simplify": lambda o: AnimUtils.simplify_curve([o], value_tolerance=1e-3),
        "extremes": lambda o: AnimUtils.reduce_to_extremes([o]),
        "optimize": lambda o: AnimUtils.optimize_keys([o], simplify_keys=True, simplify_tolerance=1e-3),
        "optimize to extremes": lambda o: AnimUtils.optimize_keys([o], value_tolerance=-1),
    }

    # Two straight lines, or two eased spans, over which the refit saw no frame; and a
    # span of a frame and a half, which it took for a bake's.
    def bound(keys):
        return 0.0101 * (max(v for _t, v in keys) - min(v for _t, v in keys))

    wrong = []
    ARCH = [(t, (t - 60) ** 2 / 36) for t in range(0, 121, 20)]
    SHORT = [(t / 2, 10 * math.sin(t / 9)) for t in range(0, 121, 3)]
    for name, keys, mode, handles in (
        ("lines set apart", ARCH, "LINEAR", ()),
        ("easings set apart", [(t, v) for t, v in ARCH if t < 61] + [(t, 0) for t in range(61, 200)], "SINE", ()),
        ("short spans", SHORT, None, {(i, "right"): (0.5, 0.5) for i in range(40)}),
    ):
        obj, curve = keyed(keys)
        shaped_to(curve, mode, handles)
        played = [(f, curve.evaluate(f)) for f in range(int(keys[-1][0]) + 1)]
        off, count = moved(obj, keys, passes["extremes"])
        if off > bound(played):
            wrong.append(f"{name}: moved {off:.4f} of {bound(played):.4f}, {count} keys")
    check("reduce_to_extremes asks every frame between keys", not wrong, "; ".join(wrong))

    # A curve that runs on in a line follows its end key's outer handle, or, where that
    # key is LINEAR, the line to its neighbor: the refit wrote over the one, and the
    # passes dropped the other.
    wrong = []
    HOLD = [(0, 0), (1, 0.0009), (6, 0.0005), (11, 0), (12, 0.0009)]
    LINE = [(t, 1e-5 * t * t) for t in range(41)]
    for name, keys, mode, handles in (
        ("level ends", [(1, 0), (2, -1), (3, -2), (4, -3)], "BEZIER", {(0, "left"): (-1, 0), (3, "right"): (1, 0)}),
        ("sloped ends", [(1, 0), (2, -1), (3, -2), (4, -3)], "BEZIER", {(0, "left"): (-1, 2), (3, "right"): (1, 2)}),
        ("a hold of lines", HOLD, "LINEAR", ()),
        ("an arc of lines", LINE, "LINEAR", ()),
        ("an eased hold", [(0, 0), (20, 0)], "SINE", {(0, "left"): (-5, -3), (1, "right"): (5, 3)}),
        ("a bent hold", HOLD, "BEZIER", {(0, "left"): (-1, 0.0004), (4, "right"): (1, -0.0007)}),
        ("one key", [(0, 0)], "BEZIER", {(0, "left"): (-1, -0.5), (0, "right"): (1, 0.5)}),
    ):
        for call in passes:
            obj, curve = keyed(keys)
            shaped_to(curve, mode, handles, "LINEAR")
            off, count = moved(obj, keys, passes[call], pad=150)
            if off > max(1.05e-3, bound(keys) if "extremes" in call else 0):
                wrong.append(f"{name}, {call}: moved {off:.5f}, {count} keys")
    check("a curve that runs on in a line runs on as it did", not wrong, "; ".join(wrong))

    # A cycle of 11.5 frames comes round half a frame on, and shows what plays between
    # two keys no frame of the first round fell in.
    wrong = []
    for call in passes:
        for mode in ("REPEAT", "MIRROR"):
            keys = [(1, 0), (2, 0), (3, 0), (4, 0), (5, 5), (9, 1), (12.5, 0)]
            if mode == "MIRROR":
                keys = [(t - 0.25, v) if t > 5 else (t, v) for t, v in keys]
            obj, curve = keyed(keys)
            shaped_to(curve, None, {(1, "right"): (0.3, 1), (2, "left"): (-0.3, 1)})
            cycle = curve.modifiers.new("CYCLES")
            cycle.mode_before = cycle.mode_after = mode
            off, count = moved(obj, keys, passes[call], pad=40)
            if off > 1.05e-3:
                wrong.append(f"{call}, {mode}: moved {off:.4f}, {count} keys")
    check("a cycle off the frames replays what plays between them", not wrong, "; ".join(wrong))

    # A modifier plays on top of the keys: sampled with it, a refit had it twice.
    obj, curve = keyed(ARCH, mode="LINEAR")
    noise = curve.modifiers.new("NOISE")
    noise.strength, noise.scale = 20.0, 3.0
    off, count = moved(obj, ARCH, passes["extremes"])
    check("reduce_to_extremes leaves a modifier to play once", off <= bound(ARCH) and not noise.mute, f"moved {off:.4f}, {count} keys")

    # A cycle shapes the automatic handles of its two end keys: muted while the keys were
    # read, it let them go, and the refit was held to another curve.
    wrong = []
    keys = [(0, 0), (1, 1), (5, 1), (6, 0), (20, 0), (21, 1), (24, 1), (26, 1), (29, 2)]
    for call in passes:
        obj, curve = keyed(keys)
        cycle = curve.modifiers.new("CYCLES")
        cycle.mode_before = cycle.mode_after = "REPEAT_OFFSET"
        curve.update()
        off, count = moved(obj, keys, passes[call], pad=40)
        if off > (0.02 if "extremes" in call else 1.05e-3):
            wrong.append(f"{call}: moved {off:.4f}, {count} keys")
    check("a cycle keeps the handles it shapes", not wrong, "; ".join(wrong))

    # Two passes, or two keys either side of one, each within the tolerance: not the two together.
    wrong = []
    DIP = [(0, 5), (5, 0.0009), (6, 0), (7, -0.0009), (100, 0), (110, 5)]
    RIPPLE = [(t, 1e-3 * math.sin(0.7 * t) + max(0, t - 140)) for t in range(160)]
    for name, keys in (("a dip", DIP), ("a ripple, then a move", RIPPLE)):
        for call in ("flat", "simplify", "optimize"):
            obj, curve = keyed(keys, mode="LINEAR")
            off, count = moved(obj, keys, passes[call])
            if off > 1.05e-3:
                wrong.append(f"{name}, {call}: moved {off:.5f}, {count} keys")
    check("no frame moves by more than one tolerance", not wrong, "; ".join(wrong))

    # Muted, a curve plays nothing, and the object stands where it was put.
    obj, curve = keyed(((0, 5), (10, 5)))
    curve.mute = True
    obj.location.x = 1.0
    off, count = moved(obj, ((0, 5), (10, 5)), optimize)
    check("optimize_keys leaves a muted curve where it is", off < 1e-6 and count == 2, f"moved {off}, {count} keys")

    # A locked curve stays as it is, by its own lock or its group's, and one asked for
    # itself is said to be locked.
    class Heard(logging.Handler):
        def emit(self, record):
            heard.append(record.getMessage())

    log, wrong = logging.getLogger("blendertk.anim_utils._anim_utils"), []
    ear = Heard()
    log.addHandler(ear)
    for lock in ("curve", "group"):
        for call, thin in passes.items():
            for keys in (((0, 0), (5, 0), (10, 0)), ((0, 0), (5, 0), (10, 0), (15, 3))):
                for named in (False, True) if call in ("flat", "simplify") else (False,):
                    obj, curve = keyed(keys)
                    if lock == "curve":
                        curve.lock = True
                    else:
                        bag = curve.id_data.layers[0].strips[0].channelbags[0]
                        curve.group = bag.groups.new("held")
                        curve.group.lock = True
                    heard = []
                    off, count = moved(obj, keys, lambda o: thin(curve if named else o))
                    if count != len(keys) or bool(heard) != named:
                        wrong.append(f"{lock}, {call}, {named=}: {count} of {len(keys)} keys, said {heard}")
    log.removeHandler(ear)
    check("a locked curve stays as it is", not wrong, "; ".join(wrong))

    # The four channels of a quaternion are read together, and scaled to one: at a
    # tolerance of 0.1 degrees each was judged by a tenth of its own numbers, and a bake
    # turned by 22. Where two keys far apart pass near nothing, a hair is a wide turn.
    from mathutils import Euler, Quaternion

    def turned(turns, step=1, path="rotation_quaternion"):
        obj = bpy.data.objects.new("turned", None)
        bpy.context.scene.collection.objects.link(obj)
        obj.rotation_mode = "QUATERNION" if path.endswith("quaternion") else "AXIS_ANGLE"
        for i, turn in enumerate(turns):
            axis, angle = turn.to_axis_angle()
            setattr(obj, path, turn if path.endswith("quaternion") else (angle, *axis))
            obj.keyframe_insert(path, frame=i * step)
        for curve in AnimUtils.get_fcurves([obj]):
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
            curve.update()
        return obj

    def turns_of(obj, end):
        out = []
        for at in range(-3, end + 4):
            bpy.context.scene.frame_set(at)
            out.append(obj.matrix_basis.to_quaternion())
        return out

    SWAY = [
        Euler([math.radians(a) for a in (60 * math.sin(t / 20), 40 * math.sin(t / 13 + 1), 25 * math.cos(t / 31))]).to_quaternion()
        for t in range(200)
    ]
    NEAR_NOTHING = [Quaternion((1, 0, 0), a) * s for a, s in ((0, 1), (0.02, 1), (0.3, -1), (0.31, -1), (0.6, 1), (0.61, 1))]
    wrong = []
    for name, turns, step, path in (
        ("a bake", SWAY, 1, "rotation_quaternion"),
        ("a bake, by axis", SWAY, 1, "rotation_axis_angle"),
        ("far apart", NEAR_NOTHING, 9, "rotation_quaternion"),
    ):
        for call, tolerance in (("flat", 0.1), ("simplify", 0.1), ("extremes", None)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            obj, end = turned(turns, step, path), (len(turns) - 1) * step
            was, thinned = turns_of(obj, end), passes[call]
            if tolerance:
                kwargs = {"value_tolerance": tolerance, "simplify_tolerance": tolerance, "simplify_keys": call == "simplify"}
                AnimUtils.optimize_keys([obj], **kwargs)
            else:
                thinned(obj)
            off = max(math.degrees(a.rotation_difference(b).angle) for a, b in zip(was, turns_of(obj, end)))
            count = sum(len(c.keyframe_points) for c in AnimUtils.get_fcurves([obj]))
            most = 4 * len(turns) * (0.7 if call != "flat" and name == "a bake" else 1)
            if off > (tolerance or 2.0) + 0.01 or count > most:
                wrong.append(f"{name}, {call}: turned {off:.3f} degrees, {count} keys")
    check("a rotation of four numbers is held to its tolerance as a turn", not wrong, "; ".join(wrong))
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # Four numbers with no size to go by: of a bone that is gone, through nothing between two
    # keys, all nothing, or with no key at all. Each raised, and left the rest of the scene.
    def boned():
        rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        rig.data.edit_bones.new("gone").tail = (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        for at in range(5):
            rig.pose.bones["gone"].keyframe_insert("rotation_quaternion", frame=at)
        bpy.ops.object.mode_set(mode="EDIT")
        rig.data.edit_bones.remove(rig.data.edit_bones["gone"])
        bpy.ops.object.mode_set(mode="OBJECT")
        return rig

    def axisless():
        obj = turned([Quaternion()] * 5, path="rotation_axis_angle")
        for curve in AnimUtils.get_fcurves([obj]):
            for key in curve.keyframe_points:
                key.co.y = 0.0
            curve.update()
        return obj

    def keyless():
        obj = turned([Quaternion()])
        for curve in AnimUtils.get_fcurves([obj]):
            curve.keyframe_points.clear()
            curve.modifiers.new("NOISE")
        return obj

    ABOUT = [Quaternion((1, 0, 0), a) for a in (0.0, 0.5, 1.0)]
    wrong = []
    for name, make, end in (
        ("of a bone that is gone", boned, 4),
        ("through nothing", lambda: turned([ABOUT[0], -ABOUT[0], -ABOUT[1], ABOUT[1], ABOUT[2]], 2), 8),
        ("of no axis", axisless, 4),
        ("of no key", keyless, 4),
    ):
        for call, thin in passes.items():
            bpy.ops.wm.read_factory_settings(use_empty=True)
            obj = make()
            was = turns_of(obj, end)
            try:
                thin(obj)
            except (ValueError, ZeroDivisionError) as error:
                wrong.append(f"{name}, {call}: {error!r}")
                continue
            off = max(math.degrees(a.rotation_difference(b).angle) for a, b in zip(was, turns_of(obj, end)))
            if off > 0.01:
                wrong.append(f"{name}, {call}: turned {off:.3f} degrees")
    check("a rotation of four numbers that come to nothing is thinned, and plays as it did", not wrong, "; ".join(wrong))
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- a tolerance of an angle is in degrees, as the panel and mayatk mean it.
    # An fcurve holds an angle in radians and every pass took its tolerance in the
    # curve's numbers: at 0.1 a turn of 5 degrees was a static curve, and went.
    # Added: 2026-12-23
    bpy.context.scene.unit_settings.scale_length = 0.01  # a length's is in centimeters
    def linked(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def drawn(owner, path, keys):
        """The first fcurve of *path* on *owner*, LINEAR through *keys*, the only one."""
        for at, _value in keys:
            owner.keyframe_insert(path, frame=at)
        curves = AnimUtils._fcurves([owner])
        for other in curves[1:]:
            AnimUtils.remove_fcurve(*AnimUtils._animating(owner.animation_data), other)
        for key, (_at, value) in zip(curves[0].keyframe_points, keys):
            key.co.y = value
            key.interpolation = "LINEAR"
        curves[0].update()
        return curves[0]

    def frames(owner):
        curves = AnimUtils._fcurves([owner])
        return [int(at) for at in AnimUtils.key_times(curves[0])] if curves else []

    rig = linked("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    rig.data.edit_bones.new("arm").tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.pose.bones["arm"].rotation_mode = "XYZ"
    lamp, prop, still = bpy.data.lights.new("spot", "SPOT"), linked("prop"), linked("still")
    prop["rotation_euler"] = 0.0  # named like an angle, a number all the same
    angles = [
        (linked("turned"), "rotation_euler"),
        (linked("offset"), "delta_rotation_euler"),
        (rig, 'pose.bones["arm"].rotation_euler'),
        (lamp, "spot_size"),
    ]
    numbers = [(prop, '["rotation_euler"]'), (still, "location")]

    # At 0.1: five degrees are a turn, 0.087 of anything else is still.
    turn, small = math.radians(5), math.radians(0.05)
    wrong = []
    for owner, path in angles + numbers:
        for top in (turn, small):
            drawn(owner, path, ((0, 0), (10, top)))
            AnimUtils.optimize_keys([owner], value_tolerance=0.1)
            left = frames(owner)
            if left != ([0, 10] if top == turn and (owner, path) in angles else []):
                wrong.append(f"{path} to {top:.4f}: keys at {left}")
            owner.animation_data_clear()
    check("a static turn is judged in degrees, any other number as it is", not wrong, "; ".join(wrong))

    # The same of a bump on a hold, by every pass that thins, handed the data-block or
    # its fcurve: that one names its action alone, which others use through other slots.
    shared = bpy.data.actions.new("shared")

    def bumped(owner, path, top):
        motion = owner.animation_data_create()
        motion.action = shared
        motion.action_slot = shared.slots.new(owner.id_type, owner.name)
        return drawn(owner, path, ((0, 0), (10, top), (20, 0), (30, 10)))

    def flat(target):
        AnimUtils.get_redundant_flat_keys([target], value_tolerance=0.1, remove=True)

    def simplify(target):
        AnimUtils.simplify_curve([target], value_tolerance=0.1)

    def extremes(target):
        AnimUtils.reduce_to_extremes([target], value_tolerance=0.1, max_error=1.0)

    def optimized(target):
        AnimUtils.optimize_keys([target], value_tolerance=0.1)

    wrong = []
    for thin, takes_curves in ((flat, True), (simplify, True), (extremes, False), (optimized, False)):
        for as_curve in (False, True) if takes_curves else (False,):
            for owner, path in angles + numbers:
                for top in (turn, small):
                    curve = bumped(owner, path, top)
                    linked("bystander").animation_data_create().action = shared
                    thin(curve if as_curve else owner)
                    if (10 in frames(owner)) != (top == turn and (owner, path) in angles):
                        wrong.append(f"{thin.__name__} {path} to {top:.4f}, as_curve={as_curve}: {frames(owner)}")
                    owner.animation_data_clear()
    check("a bump on a hold is judged in degrees too", not wrong, "; ".join(wrong))
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- a mirrored object is baked as it plays, turning past half around too
    for mode in ("XYZ", "ZXY", "QUATERNION"):
        for size in ((-1, 1, 1), (-2, -3, -0.5), (-1, -1, 1)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            o = bpy.data.objects.new("mirrored", None)
            bpy.context.scene.collection.objects.link(o)
            o.scale, o.rotation_euler = size, (0.17, 0.35, 0.2)
            for frame, turn in ((1, 0.2), (10, 7.0)):
                o.rotation_euler.z = turn
                o.keyframe_insert("rotation_euler", index=2, frame=frame)
            holder = bpy.data.objects.new("holder", None)  # what the bake plays: a turn, on whatever mode
            bpy.context.scene.collection.objects.link(holder)
            holder.rotation_mode, holder.scale = mode, size
            holder.constraints.new("COPY_TRANSFORMS").target = o

            def places():
                found = []
                for frame in range(1, 11):
                    bpy.context.scene.frame_set(frame)
                    found += [c for row in holder.matrix_world for c in row]
                return found

            was = places()
            btk.AnimUtils.bake_keys([holder], frame_range=(1, 10), clear_constraints=True)
            off = max(abs(a - b) for a, b in zip(was, places()))
            check(f"bake_keys: a mirrored object ({mode}, {size}) plays as it did", off < 1e-4, str(off))

    # ---- so is one that turns past a quarter between two keys, about any axis, and a mirrored bone
    for kind, axis, step in (("object", 0, 5), ("object", 1, 1), ("object", 2, 1), ("bone", 0, 5), ("bone", 2, 1)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig") if kind == "bone" else None)
        bpy.context.scene.collection.objects.link(rig)
        owner = rig
        if kind == "bone":
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            rig.data.edit_bones.new("arm").tail = (0, 1, 0)
            rig.data.edit_bones.new("hand").tail = (0, 1, 0)
            rig.data.edit_bones["hand"].parent = rig.data.edit_bones["arm"]
            bpy.ops.object.mode_set(mode="OBJECT")
            owner = rig.pose.bones["arm"]
        owner.rotation_mode, owner.scale = "XYZ", (-1, 1, 1)
        for frame, turn in ((1, 0.3), (21, 0.3 + math.radians(2400 / step))):  # 120 degrees between two baked keys
            owner.rotation_euler[axis] = turn
            owner.keyframe_insert("rotation_euler", index=axis, frame=frame)
        for fc in btk.AnimUtils.get_fcurves(rig):
            for key in fc.keyframe_points:
                key.interpolation = "LINEAR"
        shown = rig if kind == "object" else rig.pose.bones["hand"]

        def poses():
            found = []
            for frame in range(1, 22, step):
                bpy.context.scene.frame_set(frame)
                matrix = shown.matrix_world if kind == "object" else shown.matrix
                found += [c for row in matrix for c in row]
            return found

        was = poses()
        btk.AnimUtils.bake_keys([rig], frame_range=(1, 21), step=step)
        off = max(abs(a - b) for a, b in zip(was, poses()))
        check(f"bake_keys: a mirrored {kind} in a fast turn (axis {axis}, step {step}) plays as it did", off < 1e-4, str(off))

    # ---- what is gone is passed over
    gone = bpy.data.objects.new("gone", None)
    bpy.data.objects.remove(gone)
    for nothing in (None, gone):
        try:
            got = btk.AnimUtils.bake_keys([nothing], frame_range=(1, 2))
        except Exception as e:
            got = f"raised {type(e).__name__}: {e}"
        check("bake_keys: nothing to bake", got == [], str(got))

    # ---- a bake writes the object's own keys: another that plays the same action keeps them
    def on_x(name, action_of=None):
        o = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(o)
        if action_of is None:
            for frame, x in ((1, 0.0), (5, 4.0)):
                o.location.x = x
                o.keyframe_insert("location", index=0, frame=frame)
        else:
            o.animation_data_create().action = action_of.animation_data.action
            o.animation_data.action_slot = action_of.animation_data.action_slot
        return o

    def x_keys(o):
        return [round(k.co.y, 3) for fc in btk.CoreUtils.animating_fcurves(o) if fc.data_path == "location" and not fc.array_index
                for k in fc.keyframe_points]

    for others in (True, False):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        goal, held = on_x("goal"), on_x("held")
        goal.animation_data_clear()
        goal.location.x = 9.0
        theirs = on_x("theirs", held) if others else None
        action = held.animation_data.action
        action.use_fake_user = True
        held.constraints.new("COPY_LOCATION").target = goal
        btk.AnimUtils.bake_keys([held], frame_range=(1, 5), step=4, clear_constraints=True)
        if others:
            check("bake_keys: another that plays the same action keeps its keys", x_keys(theirs) == [0, 4], str(x_keys(theirs)))
        check(f"bake_keys: the object is baked, in its own action where it had one ({others=})",
              x_keys(held) == [9, 9] and (held.animation_data.action != action) == others, str(x_keys(held)))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    held = from_library(on_x("held")).make_local()
    theirs = held.animation_data.action
    btk.AnimUtils.bake_keys([held], frame_range=(1, 5))
    check("bake_keys: an action a library holds stays as it is, and the object plays its own",
          theirs.library and held.animation_data.action.is_editable and len(x_keys(held)) == 5, str(x_keys(held)))
    bpy.ops.wm.read_factory_settings(use_empty=True)
except Exception as e:  # noqa: BLE001
    traceback.print_exc()
    lines.append("FAIL test raised | " + repr(e))

for line in lines:
    print(line)
print(
    f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== "
    f"({passed}/{len(lines)})"
)
sys.stdout.flush()
