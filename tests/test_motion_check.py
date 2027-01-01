# !/usr/bin/python
# coding=utf-8
"""``AnimUtils.get_motion_check`` and ``compare_motion`` over real scenes: a scene left alone is ok however
its objects are driven, hidden or named, and each change to one is told with the curve and the key.
The check itself is pythontk's (``tests/test_motion_check.py`` there).

Run: blender --background --factory-startup --python blendertk/tests/test_motion_check.py
"""

import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for path in (HERE, REPO, os.path.join(os.path.dirname(REPO), "pythontk")):
    if path not in sys.path:
        sys.path.insert(0, path)

import bpy
import pythontk as ptk

import blendertk as btk

EVERY = ptk.MotionLimits(curve=1e-6, keys=1e-6, added=0)


class MotionCheckCase(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene = bpy.context.scene
        self.scene.frame_start, self.scene.frame_end = 1, 24

    def new(self, name, data=None, parent=None, **channels):
        obj = bpy.data.objects.new(name, data)
        self.scene.collection.objects.link(obj)
        obj.parent = parent
        for path, rows in channels.items():
            self.key(obj, path, rows)
        return obj

    @staticmethod
    def key(owner, path, rows):
        for frame, value in rows:
            setattr(owner, path, value)
            owner.keyframe_insert(path, frame=frame)

    @staticmethod
    def cube(name="cube"):
        mesh = bpy.data.meshes.new(name)
        at = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        mesh.from_pydata(at, [], [(0, 1, 3, 2), (4, 6, 7, 5)])
        return mesh

    @staticmethod
    def as_strip(owner, name="sway"):
        """What *owner* plays, played by a strip instead."""
        motion = owner.animation_data
        strip = motion.nla_tracks.new().strips.new(name, 1, motion.action)
        motion.action = None
        return strip

    def rig(self):
        """A leg of three bones on an IK goal, which a switch takes off it over frames 12 to 18; a hat on
        the last bone, and a skin."""
        goal = self.new("goal", location=((1, (0, 0, 4)), (12, (1.5, -1, 2)), (24, (-1, -1, 3))))
        switch = self.new("switch")
        switch["ikfk"] = 1.0
        for frame, value in ((1, 1.0), (12, 1.0), (18, 0.0)):
            switch["ikfk"] = value
            switch.keyframe_insert('["ikfk"]', frame=frame)
        rig = self.new("rig", bpy.data.armatures.new("rig"))
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        last = None
        for i in range(3):
            bone = rig.data.edit_bones.new(f"b{i}")
            bone.head, bone.tail = (0, 0.1 * (i % 2), 2 * i), (0, 0.1 * ((i + 1) % 2), 2 * i + 2)
            bone.parent, last = last, bone
        bpy.ops.object.mode_set(mode="OBJECT")
        hold = rig.pose.bones["b2"].constraints.new("IK")
        hold.target, hold.chain_count = goal, 3
        driver = hold.driver_add("influence").driver
        driver.type = "AVERAGE"
        target = driver.variables.new().targets[0]
        target.id, target.data_path = switch, '["ikfk"]'
        fk = rig.pose.bones["b0"]
        fk.rotation_mode = "XYZ"
        self.key(fk, "rotation_euler", ((1, (0, 0, 0)), (24, (0.8, 0, 0))))
        hat = self.new("hat", self.cube("hat"), rig)
        hat.parent_type, hat.parent_bone = "BONE", "b2"
        skin = self.new("skin", self.cube("skin"), rig)
        skin.modifiers.new("Armature", "ARMATURE").object = rig
        return goal, switch, rig

    def check(self, objects=None, **asked):
        return btk.AnimUtils.get_motion_check(list(self.scene.objects) if objects is None else objects, **asked)

    def compare(self, check, limits=EVERY, objects=None, **given):
        return btk.AnimUtils.compare_motion(objects, check, limits, **given)

    def codes(self, *args, **given):
        return [(i.code.partition(".")[2], i.location) for i in self.compare(*args, **given).issues]


class LeftAloneTest(MotionCheckCase):
    """Nothing done to it, every scene is the one it was, and stands as it stood."""

    def test_a_rig_however_it_is_driven(self):
        self.rig()
        self.scene.frame_set(7, subframe=0.25)
        check = self.check(attributes="ikfk")
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (7, 0.25))
        report = self.compare(check)
        self.assertTrue(report.ok, report)
        self.assertLess(report.stray, 1e-9)
        self.assertEqual(len(check.frames), 24)
        named = {t.name for t in check.tracks}
        self.assertLessEqual({"|rig|b0|b1|b2", "|rig|b0|b1|b2|hat", "|rig|skin", "|goal"}, named)

    def test_what_is_hidden_is_read_where_it_stands(self):
        """Blender works out no place for what no view shows: one read as it stands says the frame it was
        last seen at, all through."""
        ways = {
            "eye": lambda o: o.hide_set(True),
            "viewport": lambda o: setattr(o, "hide_viewport", True),
            "keyed": lambda o: self.key(o, "hide_viewport", ((1, False), (6, True))),
            "strip": lambda o: (self.key(o, "hide_viewport", ((1, False), (6, True))), self.as_strip(o)),
            "excluded": self._exclude,
        }
        for name, hide in ways.items():
            with self.subTest(name):
                self.setUp()
                obj = self.new("box", self.cube(), location=((1, (0, 0, 0)), (24, (23, 0, 0))))
                self.new("bystander")
                self.scene.frame_set(1)
                hide(obj)
                self.scene.frame_set(1)
                flags = (obj.hide_get(), obj.hide_viewport, len(obj.users_collection))
                box = self.check([obj]).tracks[0]
                self.assertGreater(box.matrices[-1, 0, 3] - box.matrices[0, 0, 3], 2299)
                self.assertEqual((obj.hide_get(), obj.hide_viewport, len(obj.users_collection)), flags)
                self.assertEqual(tuple(obj.location), (0, 0, 0), "where it was at the scene's frame")
                seen = box.values["visibility"][:, 0].tolist()
                self.assertEqual(seen, [1.0] * 5 + [0.0] * 19 if name in ("keyed", "strip") else [0.0] * 24)

    def _exclude(self, obj):
        home = bpy.data.collections.new("home")
        self.scene.collection.children.link(home)
        home.objects.link(obj)
        self.scene.collection.objects.unlink(obj)
        bpy.context.view_layer.layer_collection.children["home"].exclude = True

    def test_the_scene_is_left_at_its_time_as_its_keys_play_it(self):
        """A channel keyed at another frame shows that key's value until the frame is set, and a tool that
        reads it next would work from that: the reading must not bring it back, nor where a reader fails."""
        self.scene.frame_set(7, subframe=0.25)
        box = self.new("box", self.cube(), location=((1, (0, 0, 0)), (12, (4, 0, 0)), (24, (9, 0, 0))))

        def fails(obj):
            if self.scene.frame_current == 12:
                raise RuntimeError("no more")
            return 0

        def left():
            self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (7, 0.25))
            self.assertAlmostEqual(box.location.x, btk.AnimUtils.get_fcurves([box])[0].evaluate(7.25), 5)

        self.check([box])
        left()
        with self.assertRaisesRegex(RuntimeError, "no more"):
            self.check([box], readers={"fails": fails})
        left()

    def test_what_each_channel_plays_or_holds(self):
        """A curve of its own, the number a channel without one holds, and none where no key drives it."""
        rig = self.rig()[2]
        lamp = self.new("lamp", bpy.data.lights.new("lamp", "POINT"))
        self.key(lamp, "color", ((1, (1, 1, 1, 1)), (24, (1, 0, 0, 1))))
        self.key(lamp.data, "color", ((1, (0, 0, 1)),))
        lamp.location, lamp.rotation_euler, lamp.data.energy = (3, 0, 0), (math.radians(30), 0, 0), 50
        lamp["wear"], lamp["pair"], lamp["said"] = 2, (1.0, 4.0), "text"
        lamp.driver_add("scale", 0).driver.expression = "1.0"
        swayed = self.new("swayed", location=((1, (0, 0, 0)), (24, (4, 0, 0))))
        self.as_strip(swayed)
        curves = {t.name: t.curves for t in self.check([lamp, swayed, rig], frames=(1,)).tracks}
        own = curves["|lamp"]
        told = {name: own.get(name) for name in ("location[0]", "energy", "wear", "pair[1]", "scale[1]")}
        self.assertEqual(told, {"location[0]": 3, "energy": 50, "wear": 2, "pair[1]": 4, "scale[1]": 1})
        self.assertAlmostEqual(own["rotation_euler[0]"], 30, 4)
        self.assertNotIn("said", own)
        self.assertEqual([len(own[name].keys) for name in ("color[1]", "data.color[1]")], [2, 1])
        self.assertTrue(math.isnan(own["scale[0]"]))
        self.assertTrue(math.isnan(curves["|swayed"]["location[0]"]))
        self.assertEqual(curves["|swayed"]["scale[0]"], 1)
        self.assertEqual(curves["|rig|b0"]["scale[0]"], 1)
        self.assertIsInstance(curves["|rig|b0"]["rotation_euler[0]"], ptk.KeyCurve)

    def test_numbers_of_32_bits_are_no_drift_far_out(self):
        """At 5 km the numbers Blender keeps are 0.05 cm apart."""
        box = self.new("box", self.cube(), location=((1, (5000.1, 0, 0)), (24, (5003.7, 0, 0))))
        check = self.check([box])
        hung = self.new("hung", self.cube())
        hung.location = (5000, 0, 0)
        box.parent = hung
        for curve in btk.AnimUtils.get_fcurves([box])[:1]:
            for point in curve.keyframe_points:
                point.co_ui.y -= 5000
        report = self.compare(check, ptk.MotionLimits())
        self.assertTrue(report.ok, report)

    def test_lengths_are_centimeters_whatever_the_unit(self):
        for scale, per in ((1.0, 100.0), (0.01, 1.0)):
            self.scene.unit_settings.scale_length = scale
            box = self.check([self.new("box", self.cube(), location=((1, (3, 0, 0)),))]).tracks[0]
            self.assertAlmostEqual(box.matrices[0, 0, 3], 3 * per, 4)
            self.assertAlmostEqual(box.points.max(), per, 4)


class ChangedTest(MotionCheckCase):
    def test_a_key_moved_is_told_by_what_it_moves_and_named(self):
        goal, switch, rig = self.rig()
        check = self.check(attributes="ikfk")
        curve = btk.AnimUtils.get_fcurves([goal])[2]
        curve.keyframe_points[1].co_ui.y += 0.05
        curve.update()
        report = self.compare(check, ptk.MotionLimits())
        told = {i.location: i.message for i in report.issues}
        self.assertIn("Its location[2] is 0.05 off at frame 12: the value of key 12.", told["goal"])
        self.assertIn("b0", told)
        self.assertNotIn("hat", told)  # it hangs on the bone
        switch.keyframe_insert('["ikfk"]', frame=15)
        self.assertIn(("keys", "switch"), self.codes(check))
        for value in (0.5, 0.0):
            switch["ikfk"] = value
            switch.keyframe_insert('["ikfk"]', frame=14)
            locations = [i.location for i in self.compare(check, ptk.MotionLimits()).issues]
            self.assertIn("switch.ikfk", locations)

    def test_a_channel_that_lost_its_curve_is_the_number_it_holds(self):
        """In degrees, as the graph editor shows a turn."""
        rig = self.rig()[2]
        check = self.check([rig])
        rig.animation_data_clear()
        rig.pose.bones["b0"].rotation_euler.x = 0.0
        report = self.compare(check, ptk.MotionLimits(stray=None, value=None, curve=0.1))
        self.assertEqual([i.location for i in report.issues], ["b0.rotation_euler[0]"])
        self.assertAlmostEqual(report.curves[0].gap.distance, 45.8366, 3)

    def test_a_channel_that_is_a_choice(self):
        """Its keys are numbers, and it holds a word."""
        box = self.new("box", rotation_mode=((1, "XYZ"), (5, "QUATERNION")))
        check = self.check([box])
        box.animation_data_clear()
        box.rotation_mode = "XYZ"
        (row,) = self.compare(check, ptk.MotionLimits(curve=0.1)).curves
        self.assertEqual((row.channel, row.gap.distance, row.gap.now), ("rotation_mode", 1, 1))

    def test_a_channel_keyed_since_is_held_to_what_it_held(self):
        box = self.new("box", self.cube())
        box.location.y, box.data["wear"] = 3, 1.0
        check = self.check([box])
        self.key(box, "rotation_euler", ((1, (0, 0, 0)), (24, (0, 0, 0)), (40, (0, 0, 1))))
        self.key(box, "location", ((1, (0, 3, 0)), (24, (0, 3, 0))))
        report = self.compare(check, ptk.MotionLimits(curve=0.1))
        self.assertEqual([(i.code, i.location) for i in report.issues], [("motion.curve", "box.rotation_euler[2]")])
        box.data["wear"] = 2.0
        box.data.keyframe_insert('["wear"]', frame=1)
        self.assertIn("box.wear", [i.location for i in self.compare(check, ptk.MotionLimits(curve=0.1)).issues])

    def test_keys_put_in_a_strip_are_no_number_held(self):
        box = self.new("box", self.cube(), location=((1, (0, 0, 0)), (24, (4, 0, 0))))
        check = self.check([box])
        self.as_strip(box)
        report = self.compare(check, ptk.MotionLimits(curve=0.1))
        self.assertEqual(report.stray, 0)
        self.assertEqual({i.code for i in report.issues}, {"motion.missing"})

    def test_hidden_from_a_render_alone(self):
        box = self.new("box", self.cube(), hide_render=((1, False), (6, True)))
        check = self.check([box], attributes="hide_render")
        self.assertEqual(self.codes(check), [])
        box.animation_data_clear()
        box.hide_render = False
        (issue,) = self.compare(check, ptk.MotionLimits()).issues
        self.assertEqual((issue.code, issue.location), ("motion.value", "box.hide_render"))
        self.assertIn("0 at frame 6, where it was 1.", issue.message)

    def test_what_is_read_beside_the_place(self):
        """A camera's own number, a shape key's, and whatever a reader answers."""
        camera = self.new("cam", bpy.data.cameras.new("cam"))
        self.key(camera.data, "lens", ((1, 35.0), (24, 50.0)))
        body = self.new("body", self.cube())
        body.shape_key_add(name="Basis")
        up = body.shape_key_add(name="up")
        self.key(up, "value", ((1, 0.0), (24, 1.0)))
        readers = {"corner": lambda o: tuple(o.data.vertices[0].co) if o.type == "MESH" else None}
        given = dict(attributes=["lens", 'key_blocks["up"].value'], readers=readers)
        check = self.check(**given)
        self.assertTrue(self.compare(check).ok)
        self.assertEqual({t.name: sorted(set(t.values) - {"visibility", "hide_render"}) for t in check.tracks}, {"|cam": ["lens"], "|body": ["corner", 'key_blocks["up"].value']})
        camera.data.animation_data.action.layers[0].strips[0].channelbags[0].fcurves[0].keyframe_points[1].co_ui.y = 51
        (issue,) = self.compare(check, ptk.MotionLimits()).issues
        self.assertEqual(issue.location, "cam.lens")
        self.assertIn("Its curve is 1 off at frame 24: the value of key 24.", issue.message)
        with self.assertRaises(ValueError):
            self.check(attributes="lense")

    def test_a_reader_with_nothing_to_read_at_first(self):
        box, frame = self.new("box", self.cube()), lambda: self.scene.frame_current
        check = self.check([box], readers={"late": lambda obj: frame() if frame() > 5 else None})
        self.assertEqual(self.codes(check), [])
        check.asked["readers"]["late"] = lambda obj: 9
        self.assertEqual(self.codes(check), [("value", "box.late")])
        with self.assertRaisesRegex(ValueError, "never"):
            self.check([box], readers={"never": lambda obj: None})

    def test_a_strip_is_read_with_its_own_time(self):
        box = self.new("box", self.cube(), location=((1, (0, 0, 0)), (11, (4, 0, 0))))
        motion = box.animation_data
        motion.nla_tracks.new().strips.new("sway", 5, motion.action).scale = 1.5
        motion.action = None
        check = self.check([box])
        self.assertEqual(check.tracks[0].curves["location[0] (sway)"].times(), [5, 20])
        motion.nla_tracks[0].strips[0].action.layers[0].strips[0].channelbags[0].fcurves[0].keyframe_points[1].co_ui.y = 5
        (issue,) = self.compare(check, ptk.MotionLimits()).issues
        self.assertIn("Its location[0] (sway) is 1 off at frame 20: the value of key 20.", issue.message)

    def test_who_is_who_through_a_rename_a_parent_and_a_copy(self):
        rig = self.rig()[2]
        check = self.check([rig])
        rig.name = "other"
        self.assertEqual(self.codes(check), [])
        self.assertEqual(self.codes(check, objects=["other"]), [])
        hat = bpy.data.objects["hat"]
        bpy.data.objects.remove(hat)
        self.assertEqual(self.codes(check), [("missing", "hat")])
        for none in (["nobody"], []):
            with self.assertRaises(ptk.MotionCheck.NothingPlaced):
                self.check(none)

    def test_one_moved_in_time_is_read_at_its_own_frames(self):
        box = self.new("box", self.cube(), location=((1, (0, 0, 0)), (24, (4, 0, 0))))
        check = self.check([box])
        for curve in btk.AnimUtils.get_fcurves([box]):
            for key in curve.keyframe_points:
                key.co_ui.x += 30
            curve.update()
        self.assertEqual([code for code, _where in self.codes(check, ptk.MotionLimits())], ["strayed"])
        self.assertEqual(self.codes(check, frames=range(31, 55)), [])


if __name__ == "__main__":
    from run_tests import report_suite

    report_suite(__name__)
