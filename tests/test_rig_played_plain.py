"""A rig a build makes plays each frame as that frame by Blender's own playback, which settles nothing -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_played_plain.py

Bug, fixed 2026-12-30: the angles a turn is spelled nearest to, a driven property, were held on the stand whose
constraints' influences are driven too. Blender orders no such property against those (``upstream_patches.DRIVEN_APART``),
so a person who played the scene could see one a frame late, and what samples it evaluated each frame six times.
"""

import os
import random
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
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    COUNT, FRAMES = 60, range(1, 25)

    def keyed(name, times):
        """An empty called *name* that turns about all three axes, each by *times* degrees a frame."""
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        for frame in (FRAMES[0], FRAMES[-1]):
            obj.rotation_euler = [0.0174533 * times * by * frame for by in (1.0, -0.7, 0.4)]
            obj.keyframe_insert("rotation_euler", frame=frame)
        return obj

    def named(at):
        return f"/over/held{at}" if at % 2 else f"/held{at}"

    def mixed(at):
        """The record of the node ``held<at>``, turned by its space over keys of its own, so much of each angle: by a weight
        that goes to none, where it stands at rest. Every other one hangs in another, so its stand does in an empty of its own."""
        ease = {"in": [[-8.0, 0.0], [-8.0, 0.0]], "out": [[8.0, 0.0], [8.0, 0.0]]}
        return {
            "id": f"r{at}", "shape": "transform", "op": "blend", "target": {"id": named(at), "channels": ["rotate"]},
            "sources": [{"id": f"/space{at}", "role": "space", "weight": {"keys": {"times": [1.0, 24.0], "values": [1.0, 0.0], **ease}}}],
            "params": {
                "compose": "independent", "maintain_offset": False, "blend": 0.4, "blend_interp": "euler",
                "rest": {"rotate": [5.0, 30.0, -36.0]},
            },
        }  # fmt: skip

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = FRAMES[0], FRAMES[-1]
    made = [keyed(f"{name}{at}", 2.0 + at / 10.0) for at in range(COUNT) for name in ("held", "space")]
    over = keyed("over", 1.0)
    for obj in made[2::4]:
        obj.parent = over
    graph = {
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
        "nodes": [{"id": each} for each in ("/over", *(each for at in range(COUNT) for each in (named(at), f"/space{at}")))], "records": [mixed(at) for at in range(COUNT)],
    }  # fmt: skip
    builder = RigGraphBuilder()
    result = builder.build(graph, [*made, over])
    check("the mixes are built", len(result["built"]) == COUNT, [entry for entry in result["report"] if entry["kind"] == "failed"][:2])

    def driven(own):
        """Each custom property a driver gives a number, by its object; *own*: of those that hold another driver Blender waits with."""
        out = {}
        for obj in bpy.data.objects:
            paths = {fc.data_path for fc in obj.animation_data.drivers} if obj.animation_data else set()
            held = {path for path in paths if path.startswith("[")}
            if held and (not own or held != paths):
                out[obj.name] = sorted(held)
        return out

    check("the angles each is spelled nearest to are worked out", sum(map(len, driven(False).values())) >= COUNT, driven(False))
    check("and none is held where something else is driven", not driven(True), dict(list(driven(True).items())[:3]))
    units = [obj.name for obj in bpy.data.objects if obj.name.startswith("rig_graph.unit")]
    check("those of the stands that hang in the file's root on one empty for all", len(units) == 1 and len(driven(False).get(units[0], ())) == COUNT // 2, (units, {name: len(held) for name, held in driven(False).items() if name in units}))

    def said():
        """What each property holds, and how each node stands, at the frame the scene is at."""
        out = {(name, path): tuple(bpy.data.objects[name].path_resolve(path)) for name, paths in driven(False).items() for path in paths}
        out.update({f"held{at}": tuple(value for row in bpy.data.objects[f"held{at}"].matrix_world for value in row) for at in range(COUNT)})
        return out

    go, settled = CoreUtils.frame_player(), {}
    for frame in FRAMES:
        go(frame)
        settled[frame] = said()
    moves = sum(settled[1][what] != settled[12][what] for what in settled[1])
    check("each moves as the scene plays", moves > COUNT, moves)
    jumps = random.Random(1)
    for how, frames in {"forwards": [*FRAMES] * 4, "backwards": [*reversed(FRAMES)] * 4, "by jumps": [jumps.choice(FRAMES) for _ in range(len(FRAMES) * 4)]}.items():
        late, played = set(), 0
        for frame in frames:
            scene.frame_set(frame)
            now = said()
            off = {what for what, values in now.items() if max(abs(a - b) for a, b in zip(values, settled[frame][what])) > 1e-5}
            late, played = late | off, played + len(off)
        check(f"played {how} by Blender alone, each frame is its own", not late, f"{played} of {len(frames) * len(settled[1])} late: {sorted(map(str, late))[:3]}")

    # ---- what one took back is taken from the empty they share, which goes with the last ----
    shared = bpy.data.objects[units[0]]
    before = {name for name in shared.keys() if name.startswith("nearest")}
    builder.remove("r0")
    after = {name for name in shared.keys() if name.startswith("nearest")}
    check("one taken back leaves none of its own on the empty they share", len(before - after) == 1 and not after - before and len(shared.animation_data.drivers) == 3 * len(after), (len(before), len(after)))
    for at in range(1, COUNT):
        builder.remove(f"r{at}")
    check("which goes with the last of them", not [obj.name for obj in bpy.data.objects if obj.name.startswith("rig_graph.unit")], [obj.name for obj in bpy.data.objects][:5])
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
