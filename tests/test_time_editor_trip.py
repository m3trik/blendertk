# coding=utf-8
"""The clips of Maya's Time Editor as NLA strips: each small file of ``pythontk``'s
``time_editor_cases.json.gz`` landed, and held to what Maya 2025 played of it at each half frame.
A case is live (strips alone play it, no key is left), or plays as keys where no strips play so, or
stands where only Maya works it out; what is not live is said. Then each goes home: with the clips it
had, of as many nodes, that play what Maya played, or as keys, which is said.

Run: blender -b --factory-startup --python blendertk/tests/test_time_editor_trip.py
"""

import gzip
import json
import logging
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

CASES = os.path.join(ROOT, "pythontk", "tests", "fixtures", "time_editor_cases.json.gz")
#: ``{case: its tracks from the lowest up, each by its name and strips, and how far it turns off in degrees}``.
LIVE = {
    "one": ([("track1", ["A"])], 0.0),
    "fade": ([("track1", ["B"]), ("track1", ["A"])], 15.47),  # the channel one of them has not is played by the lower
    "fade1": ([("track1", ["B"]), ("track1", ["A"])], 0.0),
    "fade2": ([("track1", ["B"]), ("track1", ["A"])], 0.0),
    "fade3": ([("track1", ["B"]), ("track1", ["A"])], 0.0),
    "fadecustom": ([("track1", ["B"]), ("track1", ["A"])], 11.85),
    "over": ([("track2", ["B"]), ("track1", ["A"])], 16.21),
    "weight": ([("track2", ["B"]), ("track1", ["A"])], 10.41),
    "loopwhole": ([("track1", ["A"])], 0.0),
    "slowtrimloop": ([("track1", ["A"])], 0.0),
    "holdbefore": ([("track2", ["B"]), ("track1", ["A"])], 22.64),
    "tieend": ([("track2", ["B"]), ("track1", ["A"])], None),
    "nested": ([("track2", ["B"]), ("track1", ["A"])], 18.34),
    "split": ([("track1", ["A", "A1"])], 0.0),
    "qfade": ([("track1", ["B"]), ("track1", ["A"])], 2.7),
    "mute": ([("track1", ["A"]), ("track2", ["B"])], 0.0),
    "solo": ([("track1", ["A"]), ("track2", ["B"])], 0.0),
    "othercomp1": ([("track1", ["A"])], 0.0),
}
#: ``{case: what is said of it}`` of those that keep keys, all of them or a channel's.
KEYED = {
    "gaps": "its clips move other channels each", "three": "its clips move other channels each", "holdafter": "its clips move other channels each",
    "wboth": "its clips give way to each other as no tracks do", "loopbefore": "more than clips moves it",
}  # fmt: skip
#: Those that go home as the keys they landed as.
HOME_AS_KEYS = ("wboth", "loopbefore")
#: ``{case: its clips at home, where they are not all it had}``: those of a composition that does not play stay behind.
HOME = {"othercomp1": ["A"]}
UNKNOWN = {"additive": "(B) waits", "layer0": "(A) waits", "speed": "(A) waits", "match": "(B) waits", "group": "(A, B) wait"}
lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_time_editor_")
try:
    import bpy
    import pythontk as ptk
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from bpy_extras import anim_utils
    from mathutils import Quaternion

    with gzip.open(CASES, "rt", encoding="utf-8") as told:
        cases = json.load(told)

    class Heard(logging.Handler):
        said = []

        def emit(self, record):
            if record.levelno >= logging.WARNING:
                self.said.append(record.getMessage())

    MayaSceneImport().logger.addHandler(Heard())

    def landed(case):
        """How far *case* lands from what Maya plays: its place in centimeters, on whole frames and
        between, and its turn in degrees; its object; and what was said."""
        del Heard.said[:]
        path = os.path.join(tmp, f"{case}.ma")
        with open(path, "w", encoding="utf-8") as plain:
            plain.write('//Maya ASCII 2025 scene\nrequires maya "2025";\n' + cases[case]["ma"])
            plain.write('createNode script -n "sceneConfigurationScriptNode";\n\tsetAttr ".b" -type "string" "playbackOptions -min 1 -max 70 -ast 1 -aet 70 ";\n\tsetAttr ".st" 6;\n')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        hero, scene, plays, off, turned, first = bpy.data.objects["hero"], bpy.context.scene, cases[case]["plays"], [0.0, 0.0], 0.0, None
        for step in range(len(plays["tx"])):
            scene.frame_set(10 + step // 2, subframe=step % 2 / 2.0)
            world = hero.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world
            at = max(abs(world.translation.x * 100.0 - plays["tx"][step]), abs(world.translation.z * 100.0 - plays["ty"][step]))
            off[step % 2] = max(off[step % 2], at)
            x, y, z, w = ptk.MaMatrix.quaternion(ptk.MaMatrix.rotation([math.radians(plays[axis][step]) for axis in ("rx", "ry", "rz")]))
            stands = world.to_quaternion() @ Quaternion((w, x, y, z)).inverted()  # the one turn from Maya's world to Blender's
            first = first or stands
            turned = max(turned, math.degrees(2.0 * math.acos(min(abs(stands.dot(first)), 1.0))))
        return off, turned, hero, list(Heard.said)

    def clips(path):
        """The clips of the file at *path*, the nodes they are made of, and what it plays."""
        values = ptk.MaEval(ptk.MaText.load(path))
        laid = sorted(
            (clip.laid.name, clip.laid.track, clip.mute, *(round(value, 3) for value in (clip.laid.low, clip.laid.start, clip.laid.first, clip.laid.last, clip.laid.scale, clip.laid.repeat, clip.laid.full, clip.laid.high)), *("keyed" if isinstance(how, ptk.KeyCurve) else how for how in (clip.laid.weight, clip.laid.fade)))
            for clip in values.editor.clips
        )
        kinds = [node.type for node in values.scene.nodes.values() if node.type.startswith(("timeEditor", "animCurve")) and not node.default]
        return laid, {kind: kinds.count(kind) for kind in kinds}, values

    def home(case):
        """*case*, as it stands here, taken home and held to what it was."""
        path = os.path.join(tmp, f"{case}_home.ma")
        said = [line for line in MaStating.save(path).notices if "Time Editor" in line]
        (was, kinds, _values), (now, has, values) = clips(os.path.join(tmp, f"{case}.ma")), clips(path)
        if case in HOME_AS_KEYS:
            check(f"{case}: home as keys", now == [], now)
            return
        check(f"{case}: home with the clips it had", now == [clip for clip in was if clip[0] in HOME.get(case, clip)], (was, now))
        check(f"{case}: home of as many nodes", case in HOME or has == kinds, (kinds, has))
        check(f"{case}: and nothing is said to be keys", not any("as keys" in line for line in said), said)
        hero, plays, off, turned = values.scene.find("hero")[0], cases[case]["plays"], 0.0, 0.0
        for step in range(0, len(plays["tx"]), 3):
            values.go(10 + step / 2.0)
            off = max(off, abs(values.number(hero, "translateX") - plays["tx"][step]), abs(values.number(hero, "translateY") - plays["ty"][step]))
            one, two = (ptk.MaMatrix.quaternion(ptk.MaMatrix.rotation(angles)) for angles in ([values.number(hero, f"rotate{axis}") for axis in "XYZ"], [math.radians(plays[axis][step]) for axis in ("rx", "ry", "rz")]))
            turned = max(turned, math.degrees(2.0 * math.acos(min(abs(ptk.MaMatrix.dot(one, two)), 1.0))))
        # (keys of a quaternion are those of angles at home, near it)
        check(f"{case}: and plays what Maya played", off < 3e-3 and turned < (1.0 if case == "qfade" else 1e-2), (off, turned))

    for case, (tracks, bends) in LIVE.items():
        off, turned, hero, said = landed(case)
        ad = hero.animation_data
        check(f"{case}: stands where Maya puts it, each half frame", max(off) < 3e-3, off)
        has = [(track.name, [strip.name for strip in track.strips]) for track in ad.nla_tracks]
        check(f"{case}: by strips alone, on tracks called as Maya's", ad.action is None and has == tracks, (ad.action, has))
        check(f"{case}: muted where Maya's is", [track.mute for track in ad.nla_tracks] == [case in ("mute", "solo") and name == "track2" for name, _strips in tracks])
        tells = [line for line in said if "otherwise than in Maya" in line]
        if bends is not None:
            check(f"{case}: turned as Maya turns it, or as far off as is said", turned < bends + 0.5 and bool(tells) == (bends > 0.0), (turned, tells))
        check(f"{case}: and nothing else is said", len(said) == len(tells) + (case == "othercomp1"), said)
        home(case)

    # -------------------------------------------------- a lone clip where its source was keyed, with a
    # track laid over it that adds: both go home as layers, not as keys.
    _off, _turned, hero, _said = landed("one")
    check("one: told by its composition to be a clip", hero.get("maya_composition") == "Comp1", dict(hero.items()))
    lone = hero.animation_data.nla_tracks[0].strips[0]
    lone.frame_start_ui = lone.action_frame_start
    nudge = bpy.data.actions.new("Nudge")
    slot = nudge.slots.new("OBJECT", "hero")
    curve = anim_utils.action_ensure_channelbag_for_slot(nudge, slot).fcurves.new("location", index=0)
    for frame, value in ((20, 0.0), (30, 0.5)):
        curve.keyframe_points.insert(frame, value)
    strip = hero.animation_data.nla_tracks.new().strips.new("Nudge", 20, nudge)
    strip.action_slot, strip.blend_type = slot, "COMBINE"
    path = os.path.join(tmp, "over.ma")
    said = MaStating.save(path).notices
    values = ptk.MaEval(ptk.MaText.load(path))
    layers = [ptk.MaText.given(node) for node in values.scene.nodes.values() if node.type == "animLayer" and not node.default]
    check("one: with a track that adds over it, both are layers", "NlaTrack" in "".join(layers) and values.editor.clips == [] and not any("as keys" in line for line in said), (layers, said))

    for case, why in KEYED.items():
        off, _turned, hero, said = landed(case)
        check(f"{case}: what no strips play so is keys, right on each frame", off[0] < 3e-3 and hero.animation_data.action is not None, off)
        check(f"{case}: and is said", any("as keys" in line and why in line for line in said), said)
        home(case)

    for case, who in UNKNOWN.items():
        _off, _turned, hero, said = landed(case)
        ad = hero.animation_data
        check(f"{case}: what only Maya works out stands, its clips kept", (ad is None or not len(ad.nla_tracks)) and any(action.name.startswith("Walk") for action in bpy.data.actions))
        check(f"{case}: and is said by its clip", any(who in line and "Time Editor" in line for line in said), said)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
