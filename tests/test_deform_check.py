# !/usr/bin/python
# coding=utf-8
"""``RigUtils.get_deform_check`` / ``compare_deform``, on skins whose answer is known. What the check itself
says is pythontk's to prove (``pythontk/tests/test_deform_check.py``); this proves Blender hands it what
holds the mesh, and where. Maya's half: ``mayatk/tests/test_deform_check.py``.

Run: blender --background --factory-startup --python blendertk/tests/test_deform_check.py
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for path in (HERE, REPO, os.path.join(os.path.dirname(REPO), "pythontk")):
    if path not in sys.path:
        sys.path.insert(0, path)

import bmesh
import bpy
import numpy as np
import pythontk as ptk

from blendertk.rig_utils._deform_check import _DeformCheckInternal
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.testing.trial_host import BlenderTrialHost

AROUND, ALONG = 16, 25


class DeformCheckCase(unittest.TestCase):
    """A leg: a tube on a hip, a knee and a foot, 4 units apart, the bones near a vertex holding it by its height."""

    def setUp(self):
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.rig = RigUtils.create_armature("rig")
        RigUtils.add_bone_chain(self.rig, [(0, 0, 4 * i) for i in range(4)])
        for bone, name in zip(self.rig.data.bones, ("hip", "knee", "foot")):
            bone.name = name
        for bone in self.rig.pose.bones:
            bone.rotation_mode = "XYZ"
        self.leg = self.tube("leg")

    def tube(self, name, along=ALONG, bones=("hip", "knee", "foot")):
        turn = np.arange(AROUND) * 2 * np.pi / AROUND
        rings = [np.stack([np.cos(turn), np.sin(turn), np.full(AROUND, z)], axis=1) for z in np.linspace(0, 12, along)]
        faces = [
            [
                AROUND * ring + i,
                AROUND * ring + (i + 1) % AROUND,
                AROUND * (ring + 1) + (i + 1) % AROUND,
                AROUND * (ring + 1) + i,
            ]
            for ring in range(along - 1)
            for i in range(AROUND)
        ]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(np.concatenate(rings).tolist(), [], faces)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        for i, bone in enumerate(bones):
            group = obj.vertex_groups.new(name=bone)
            for vertex in mesh.vertices:
                much = min(1, max(0, 1 - abs(min(10, max(2, vertex.co.z)) - 4 * i - 2) / 4))
                if much:
                    group.add([vertex.index], much, "REPLACE")
        RigUtils.bind_armature(obj, self.rig, auto_weights=False)
        return obj

    def bend(self, degrees=60):
        self.rig.pose.bones["knee"].rotation_euler.x = np.radians(degrees)

    @staticmethod
    def hold(obj, vertex, name="hip"):
        """Gives a vertex to one bone."""
        for group in obj.vertex_groups:
            group.remove([vertex])
        obj.vertex_groups[name].add([vertex], 1.0, "REPLACE")

    @staticmethod
    def codes(report):
        return [issue.code.partition(".")[2] for issue in report.issues]


class TestWhatIsRead(DeformCheckCase):
    @staticmethod
    def reading(*objects):
        (reading,) = _DeformCheckInternal._deform_readings([objects], None)
        return reading

    def test_where_each_bone_alone_puts_a_vertex(self):
        """Held to the vertex given to each bone in turn, posed, the rig and the mesh moved apart."""
        self.bend()
        self.rig.pose.bones["foot"].rotation_euler = (0, 0.5, 0.7)
        self.rig.location, self.rig.scale = (1, 2, 3), (1, 1.2, 0.8)
        self.leg.location.x, self.leg.rotation_euler.z = 0.3, 0.4
        for smooth in (False, True):
            with self.subTest(smooth=smooth):
                if smooth:  # a mesh in another shape than the one it was bound in
                    self.leg.shape_key_add(name="Basis")
                    key = self.leg.shape_key_add(name="wide")
                    for point in key.data:
                        point.co.x *= 1.5
                    key.value = 0.8
                skin = self.reading(self.leg).skin
                self.assertEqual((skin.influences, skin.parents), (["rig|hip", "rig|knee", "rig|foot"], [-1, 0, 1]))
                vertex = 8 * AROUND  # between the hip and the knee
                rows = np.flatnonzero(skin.vertices == vertex)
                self.assertEqual(len(rows), 2)
                for row in rows:
                    copy = self.leg.copy()
                    copy.data = self.leg.data.copy()
                    bpy.context.scene.collection.objects.link(copy)
                    self.hold(copy, vertex, skin.influences[skin.which[row]].rpartition("|")[2])
                    there = self.reading(copy).poses["as it stands"][vertex]
                    np.testing.assert_allclose(skin.alone[row], there, atol=1e-5)
                    bpy.data.objects.remove(copy)

    def test_where_a_bone_turns_is_where_it_stands(self):
        self.bend()
        self.rig.location.x = 5
        skin = self.reading(self.leg).skin
        stands = [self.rig.matrix_world @ bone.head for bone in self.rig.pose.bones]
        np.testing.assert_allclose(skin.pivots, stands, atol=1e-6)

    def test_weights_are_read_as_blender_uses_them(self):
        """Made to add up to 1; those of a bone that deforms nothing, or of no bone, are none."""
        for name, much in (("knee", 0.2), ("hip", 0.6)):
            self.leg.vertex_groups[name].add([0], much, "REPLACE")
        self.leg.vertex_groups.new(name="mask").add([0], 1.0, "REPLACE")
        self.rig.data.bones["foot"].use_deform = False
        skin = self.reading(self.leg).skin
        self.assertEqual(skin.influences, ["rig|hip", "rig|knee"])
        self.assertEqual(
            [(int(w), round(float(m), 6)) for v, w, m in zip(skin.vertices, skin.which, skin.weights) if v == 0],
            [(0, 0.75), (1, 0.25)],
        )

    def test_how_it_is_blended_and_what_has_no_skin(self):
        modifier = self.leg.modifiers[0]
        self.assertEqual(self.reading(self.leg).skin.dual, 0)
        modifier.use_deform_preserve_volume = True
        self.assertEqual(self.reading(self.leg).skin.dual, 1)
        modifier.show_viewport = False
        self.assertIsNone(self.reading(self.leg).skin)

    def test_what_modifiers_make_has_its_weights_too(self):
        copy = self.tube("copy")
        for obj in (self.leg, copy):
            obj.modifiers.new("smooth", "SUBSURF").levels = 1
        self.bend()
        report = RigUtils.compare_deform(copy, self.leg)
        self.assertGreater(report.judged, len(copy.data.vertices))
        self.assertTrue(report.ok, report)
        self.hold(copy, 200)
        self.assertIn("weights", self.codes(RigUtils.compare_deform(copy, self.leg)))

    def test_what_is_beneath_what_is_given(self):
        above = bpy.data.objects.new("above", None)
        bpy.context.scene.collection.objects.link(above)
        self.leg.parent = above
        for given in ("above", [above, self.leg]):
            self.assertEqual(RigUtils.get_deform_check(given).count, len(self.leg.data.vertices))
        check = RigUtils.get_deform_check("above")
        self.hold(self.leg, 200)
        self.assertEqual(RigUtils.compare_deform("above", check).past, [200])

    def test_several_in_any_order(self):
        """Two rigs alike to the names of their bones, and one mesh blended another way."""
        mesh, rig = self.leg, self.rig
        self.rig = rig.copy()  # of the same bones, beside it
        self.rig.name, self.rig.location.x = "twin", 9
        bpy.context.scene.collection.objects.link(self.rig)
        other = self.tube("other")
        other.location.x = 9
        other.modifiers[0].use_deform_preserve_volume = True
        self.assertEqual(self.reading(mesh, other).skin.influences[::3], ["rig|hip", "twin|hip"])
        report = RigUtils.compare_deform([other, mesh], [mesh, other])
        self.assertEqual((report.issues, report.matched), ([], "place"), report)
        for modifier, dual in ((mesh.modifiers[0], True), (other.modifiers[0], False)):
            modifier.use_deform_preserve_volume = dual
        check = RigUtils.get_deform_check([other, mesh])
        for modifier, dual in ((mesh.modifiers[0], False), (other.modifiers[0], True)):
            modifier.use_deform_preserve_volume = dual
        self.assertEqual(self.codes(RigUtils.compare_deform([mesh, other], check)), ["method"])  # they swapped

    def test_what_holds_no_mesh(self):
        bpy.context.scene.collection.objects.link(bpy.data.objects.new("bare", None))
        for pair in (("bare", "leg"), ("leg", "bare"), ([], "leg"), ("gone", "leg")):
            with self.subTest(pair), self.assertRaisesRegex(ValueError, "is a mesh"):
                RigUtils.compare_deform(*pair)


class TestWhatIsSaid(DeformCheckCase):
    def test_a_vertex_held_wrong_is_named_in_a_mesh_edited_in_place(self):
        check = RigUtils.get_deform_check("leg")
        self.assertTrue(RigUtils.compare_deform("leg", check).ok)
        self.hold(self.leg, 200)
        report = RigUtils.compare_deform("leg", check)
        self.assertEqual((self.codes(report), report.past), (["weights"], [200]))
        self.assertEqual((report.turns[0].gained, report.turns[0].now), ("hip", 0))
        let = RigUtils.compare_deform("leg", check, ptk.DeformLimits(most=1))
        self.assertEqual((let.ok, [i.code for i in let.allowed]), (True, ["deform.weights"]))

    def test_a_mesh_cut_otherwise_and_a_bone_or_the_skin_lost(self):
        self.assertTrue(RigUtils.compare_deform(self.tube("fewer", along=13), self.leg).ok)
        lame = self.tube("lame", bones=("hip", "knee"))
        self.assertEqual(self.codes(RigUtils.compare_deform(lame, self.leg))[-2:], ["lost", "unweighted"])
        lame.modifiers.clear()
        self.assertEqual(self.codes(RigUtils.compare_deform(lame, self.leg)), ["unbound"])

    def test_several_are_read_as_one(self):
        self.assertTrue(RigUtils.compare_deform([self.tube("one"), self.tube("two")], self.leg).ok)


class TestThePoses(DeformCheckCase):
    def setUp(self):
        super().setUp()
        for frame, degrees in ((1, 0), (10, 90)):
            self.bend(degrees)
            self.rig.pose.bones["knee"].keyframe_insert("rotation_euler", frame=frame)
        bpy.context.scene.frame_set(4)

    def test_what_no_weight_shows_the_frames_do(self):
        """A shape that comes in with the frames, and goes."""
        self.leg.shape_key_add(name="Basis")
        key = self.leg.shape_key_add(name="out")
        key.data[100].co.y += 1
        for frame, much in ((1, 0), (10, 1)):
            key.value = much
            key.keyframe_insert("value", frame=frame)
        check, still = (RigUtils.get_deform_check(self.leg, poses) for poses in ([1, 5.5, 10], None))
        self.assertEqual(check.poses, ["frame 1", "frame 5.5", "frame 10"])
        self.assertTrue(RigUtils.compare_deform(self.leg, check).ok)
        self.leg.data.shape_keys.animation_data_clear()
        key.value = 0
        report = RigUtils.compare_deform(self.leg, check)
        self.assertEqual((self.codes(report), report.stray.vertex, report.stray.pose), (["strayed"], 100, "frame 10"))
        self.assertEqual(bpy.context.scene.frame_current, 4)
        self.assertGreater(still.size, 0)

    def test_what_is_posed_by_hand_stays_and_a_pose_is_made_once_for_both(self):
        self.bend(12)  # over its key
        copy, made = self.tube("copy"), []

        def straight():
            made.append(self.rig.pose.bones["knee"].rotation_euler.x)
            self.bend(-30)

        report = RigUtils.compare_deform(copy, self.leg, poses={"straight": straight})
        self.assertTrue(report.ok, report)
        self.assertAlmostEqual(made[0], np.radians(12), 5)
        self.assertEqual(len(made), 1)
        self.assertTrue(report.moves)

    def test_a_mesh_that_is_hidden_deforms_all_the_same(self):
        copy = self.tube("copy")
        self.leg.hide_set(True)
        for frame, off in ((1, False), (5, True)):
            copy.hide_viewport = off
            copy.keyframe_insert("hide_viewport", frame=frame)
        copy.hide_viewport = False
        for poses in (None, [1, 5, 10]):
            with self.subTest(poses):
                report = RigUtils.compare_deform(copy, self.leg, poses=poses)
                self.assertTrue(report.ok, report)
        self.assertGreater(np.ptp(RigUtils.get_deform_check(self.leg)._original.rest[:, 1]), 3)  # it is bent
        self.assertTrue(self.leg.hide_get())
        copy.animation_data_clear()
        driver = copy.driver_add("hide_viewport").driver
        driver.expression = "frame > 3"
        for frame, poses in ((1, [1, 5, 10]), (10, None)):
            bpy.context.scene.frame_set(frame)
            with self.subTest("driven", poses=poses):
                report = RigUtils.compare_deform(copy, self.leg, poses=poses)
                self.assertTrue(report.ok, report)

    def test_a_hidden_mesh_stands_after_where_it_did(self):
        for frame, x in ((1, 0.0), (10, 5.0)):
            self.leg.location.x = x
            self.leg.keyframe_insert("location", frame=frame)
        bpy.context.scene.frame_set(1)
        self.leg.hide_viewport = True
        RigUtils.get_deform_check([self.leg], poses=[1, 10])
        self.assertEqual((self.leg.location.x, self.leg.hide_viewport), (0, True))

    def test_a_mesh_in_edit_mode_is_read_as_it_is_being_edited(self):
        """Posed, with its weights, and with what was edited since it went there."""
        self.bend()
        check = RigUtils.get_deform_check(self.leg)
        bpy.context.view_layer.objects.active = self.leg
        bpy.ops.object.mode_set(mode="EDIT")
        self.addCleanup(bpy.ops.object.mode_set, mode="OBJECT")
        for original in (check, self.leg):
            report = RigUtils.compare_deform(self.leg, original)
            self.assertEqual((report.issues, report.judged), ([], check.count))
        edited = bmesh.from_edit_mesh(self.leg.data)
        edited.verts.ensure_lookup_table()
        hip = self.leg.vertex_groups["hip"].index
        held = edited.verts[200][edited.verts.layers.deform.active]
        held.clear()
        held[hip] = 1.0
        self.assertEqual(RigUtils.compare_deform(self.leg, check).past, [200])
        self.assertEqual(self.leg.mode, "EDIT")


class TestWhatATrialIsTold(DeformCheckCase):
    """``blendertk.Trial(..., keeps=["deform"])``."""

    def setUp(self):
        super().setUp()
        bpy.ops.mesh.primitive_cube_add(location=(9, 0, 0))
        self.other = bpy.context.active_object
        self.said = BlenderTrialHost.CHECKS["deform"](["leg"])

    def test_what_keeps_it_says_nothing(self):
        self.leg.name = "other"
        bpy.ops.mesh.primitive_cube_add(location=(30, 0, 0))
        self.assertEqual(self.said(), [])

    def test_a_weight_changed_and_the_limits_of_the_line(self):
        loose = BlenderTrialHost.CHECKS["deform"](["leg"], ptk.DeformLimits(stray=90))
        self.hold(self.leg, 200)
        (said,) = self.said()
        self.assertRegex(said.sentence, "^(knee|foot): 1 vertex, up to .*vertex 200: ")
        self.assertEqual(loose(), [])

    def test_a_skin_lost_a_mesh_gone_and_its_faces_another_objects(self):
        self.leg.modifiers.clear()
        self.assertEqual([i.sentence for i in self.said()], ["No skin holds its vertices; 3 influences held the original there."])
        bpy.data.objects.remove(self.leg)
        self.assertEqual([i.sentence for i in self.said()], ["its mesh is gone"])
        self.tube("again")
        self.assertEqual(self.said(), [])

    def test_an_object_with_no_skin_has_nothing_to_keep(self):
        for given in ([self.other.name], []):
            self.assertEqual(BlenderTrialHost.CHECKS["deform"](given)(), [])


if __name__ == "__main__":
    from run_tests import report_suite

    report_suite(__name__)
