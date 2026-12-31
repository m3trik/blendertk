# !/usr/bin/python
# coding=utf-8
"""``UvUtils.get_uv_check`` / ``compare_uvs`` and the one rule a lightmap's layout is held to
(``UvDiagnostics.is_bakeable_lightmap``), on meshes whose answer is known. What the check itself
says is pythontk's to prove (``pythontk/tests/test_uv_check.py``); this proves Blender hands it the
layout Blender draws. Maya's half: ``mayatk/tests/test_uv_check.py``.

Run: blender --background --factory-startup --python blendertk/tests/test_uv_check.py
"""

import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PYTHONTK = os.path.join(os.path.dirname(REPO), "pythontk")
for path in (HERE, REPO, PYTHONTK, os.path.join(PYTHONTK, "tests", "fixtures")):
    if path not in sys.path:
        sys.path.insert(0, path)

import bmesh
import bpy
import numpy as np
import pythontk as ptk
import uv_layouts

from blendertk.core_utils.diagnostics.uv_diag import UvDiagnostics
from blendertk.edit_utils._edit_utils import EditUtils
from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker
from blendertk.testing.trial_host import BlenderTrialHost
from blendertk.uv_utils._uv_utils import UvUtils


def made(points, faces, uvs, name="layout"):
    """An object of *faces* (vertex numbers, any lengths) with *uvs* a corner of each, in a layer
    named UVMap. Blender has a UV for every corner: one never laid is at 0, 0."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(map(float, p)) for p in points], [], [[int(v) for v in face] for face in faces])
    layer = mesh.uv_layers.new(name="UVMap")
    laid = np.nan_to_num(np.concatenate([np.asarray(row, dtype=float) for row in uvs]))
    layer.data.foreach_set("uv", laid.astype(np.float32).reshape(-1))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def shifted(obj, name, by, loops=slice(None)):
    """Slides the UVs of *obj*'s layer *name* by *by* in u, all of them or those of *loops*."""
    data = obj.data.uv_layers[name].data
    uvs = np.empty(len(data) * 2, dtype=np.float32)
    data.foreach_get("uv", uvs)
    uvs.reshape(-1, 2)[loops, 0] += by
    data.foreach_set("uv", uvs)


class UvCheckCase(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)

    @staticmethod
    def layout(name):
        row = next(row for row in uv_layouts.cases() if row.name == name)
        return made(row.points, row.faces, row.uvs)

    @staticmethod
    def ball():
        bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=6)
        return bpy.context.active_object

    @staticmethod
    def cube():
        bpy.ops.mesh.primitive_cube_add()
        return bpy.context.active_object


class TestTheLightmapRule(UvCheckCase):
    def test_every_known_layout_is_told_for_what_it_is(self):
        for layout in uv_layouts.cases():
            with self.subTest(layout.name):
                obj = made(layout.points, layout.faces, layout.uvs)
                fault = layout.fault.replace("unmapped", "collapsed")  # its corners are all at 0, 0
                self.assertEqual(UvDiagnostics.is_bakeable_lightmap(obj, "UVMap"), not fault)
                report = UvUtils.get_uv_check(obj, "UVMap").report(ptk.UvLimits.lightmap())
                self.assertEqual([i.code for i in report.issues], [fault] if fault else [])

    def test_the_limit_is_a_texel_of_the_map_asked_for(self):
        """Half a texel over at 1024 is two at 4096."""
        obj = self.layout("over by half a texel")
        self.assertTrue(UvDiagnostics.is_bakeable_lightmap(obj, "UVMap", 1024))
        self.assertFalse(UvDiagnostics.is_bakeable_lightmap(obj, "UVMap", 4096))

    def test_a_layout_a_hair_over_itself_is_kept_and_a_small_part_on_a_large_one_is_remade(self):
        rows = (
            ("over by half a texel", 1024, True),
            ("over by half a texel", 4096, False),
            ("a part 20 texels wide on a large one", 1024, False),
        )
        for name, map_size, kept in rows:
            with self.subTest(name, map_size=map_size):
                obj = self.layout(name)
                obj.data.uv_layers.new(name="Lightmap")  # a copy of the active one
                before = UvUtils.get_uv_check(obj, "Lightmap")
                UvUtils.create_lightmap_uvs([obj], map_size=map_size, quiet=True)
                self.assertEqual(UvUtils.compare_uvs(obj, before, "Lightmap").ok, kept)
                self.assertTrue(UvDiagnostics.is_bakeable_lightmap(obj, "Lightmap"))

    def test_a_bake_holds_a_layout_to_its_own_maps_size(self):
        class Stop(Exception):
            pass

        for packing in ("atlas", "per_object"):
            cube, baker = self.cube(), LightmapBaker(resolution=2048)
            with self.subTest(packing), mock.patch.object(UvUtils, "create_lightmap_uvs", side_effect=Stop) as asked:
                with self.assertRaises(Stop):
                    baker.bake([cube], packing=packing, output_dir=bpy.app.tempdir)
                self.assertEqual(asked.call_args.kwargs["map_size"], 2048)

    def test_a_made_layout_that_does_not_bake_is_named_with_what_is_wrong_with_it(self):
        cube, faults = self.cube(), UvUtils._lightmap_faults

        def slid(obj, uv_set, map_size):
            """What is wrong with the layout, had the unwrap laid it a square aside."""
            shifted(obj, uv_set, 1.0)
            return faults(obj, uv_set, map_size)

        with (
            mock.patch.object(UvUtils, "_lightmap_faults", side_effect=slid),
            mock.patch.object(UvUtils.logger, "warning") as warned,
        ):
            UvUtils.create_lightmap_uvs([cube])
        (said,) = [str(call.args[0]) for call in warned.call_args_list]
        self.assertIn(cube.name, said)
        self.assertRegex(said, "6 faces reach outside the 0-1 square, by up to [0-9.]+")
        self.assertNotIn("lie on others", said)

    def test_a_set_that_is_not_there_does_not_bake(self):
        cube = self.cube()
        self.assertFalse(UvDiagnostics.is_bakeable_lightmap(cube, "Lightmap"))
        self.assertFalse(UvDiagnostics.is_bakeable_lightmap(cube, ""))


class TestTheLayoutBlenderDraws(UvCheckCase):
    #: An L whose first corner does not see its last arm, and a square in its notch.
    ELL = [(2, 0), (2, 2), (1, 2), (1, 1), (0, 1), (0, 0)]
    NOTCH = [(0, 1), (1, 1), (1, 2), (0, 2)]

    def test_an_island_in_a_concave_ones_notch_lies_on_nothing(self):
        flat = np.array(self.ELL + self.NOTCH, dtype=float)
        points = np.c_[flat, np.r_[np.zeros(6), np.ones(4)]]
        obj = made(points, [range(6), range(6, 10)], [flat[:6] / 2, flat[6:] / 2])
        self.assertEqual(UvUtils.get_uv_check(obj).overlap().faces, [])
        self.assertTrue(UvDiagnostics.is_bakeable_lightmap(obj, "UVMap"))
        self.assertEqual(UvUtils._island_overlaps([obj]), 0)

    def test_a_mesh_being_edited_is_read_as_it_is_edited(self):
        cube = self.cube()
        before, meshes = UvUtils.get_uv_check(cube), len(bpy.data.meshes)
        bpy.context.view_layer.objects.active = cube
        bpy.ops.object.mode_set(mode="EDIT")
        self.assertTrue(UvUtils.compare_uvs(cube, before).ok)
        edited = bmesh.from_edit_mesh(cube.data)
        uv = edited.loops.layers.uv.active
        edited.faces.ensure_lookup_table()
        for loop in edited.faces[2].loops:
            loop[uv].uv.x += 0.1
        for vert in edited.verts:
            vert.co.z += 5
        change = UvUtils.compare_uvs(cube, before)
        self.assertEqual((change.moved, round(change.drift, 5)), ([2], 0.1))
        uvs, points = UvUtils.get_uv_world_triangles(cube)
        self.assertEqual((len(uvs), round(float(points[..., 2].min()), 5)), (12, 4.0))
        self.assertEqual((cube.mode, len(bpy.data.meshes)), ("EDIT", meshes))


class TestTheHalves(UvCheckCase):
    def test_a_layout_is_kept_through_a_move_and_a_new_order_of_faces(self):
        ball = self.ball()
        ball.location, ball.rotation_euler = (5, 1, 2), (0.2, 0.4, 0.6)
        before = UvUtils.get_uv_check(ball)  # read where it stands now: Blender has evaluated nothing yet
        cut = ball.copy()
        cut.data = ball.data.copy()
        bpy.context.scene.collection.objects.link(cut)
        mesh = bmesh.new()
        mesh.from_mesh(cut.data)
        bmesh.ops.triangulate(mesh, faces=mesh.faces[:])
        mesh.to_mesh(cut.data)
        mesh.free()
        change = UvUtils.compare_uvs(cut, before)
        self.assertEqual((change.ok, change.matched), (True, "place"))
        ball.location = (-5, 0, 0)
        change = UvUtils.compare_uvs(ball, before)
        self.assertEqual((change.ok, change.matched), (True, "number"))

    def test_faces_turned_over_keep_their_uvs_wherever_the_mesh_went(self):
        ball = self.ball()
        before = UvUtils.get_uv_check(ball)
        ball.location.y = 4
        for polygon in ball.data.polygons[3:9]:
            polygon.flip()
        ball.data.update()
        change = UvUtils.compare_uvs(ball, before)
        self.assertEqual((change.ok, change.matched), (True, "number"), change.issues)

    def test_one_no_view_shows_is_read_where_it_stands(self):
        cube, hidden = self.cube(), bpy.data.collections.new("hidden")
        bpy.context.scene.collection.children.link(hidden)
        hidden.objects.link(cube)
        cube.users_collection[0].objects.unlink(cube)
        bpy.context.view_layer.layer_collection.children["hidden"].exclude = True
        cube.location.x = 7
        self.assertAlmostEqual(float(UvUtils.get_uv_check(cube).points[..., 0].max()), 8.0, places=5)

    def test_the_faces_that_moved_are_named(self):
        ball = self.ball()
        before = UvUtils.get_uv_check(ball)
        shifted(ball, "UVMap", 0.01, list(ball.data.polygons[3].loop_indices))
        self.assertEqual(UvUtils.compare_uvs(ball, before).moved, [3])

    def test_the_set_named_is_the_one_read(self):
        cube = self.cube()
        cube.data.uv_layers.new(name="second")
        shifted(cube, "second", 0.5)
        self.assertEqual(cube.data.uv_layers.active.name, "UVMap")
        first = UvUtils.get_uv_check(cube, "UVMap")
        self.assertTrue(UvUtils.compare_uvs(cube, first).ok)
        change = UvUtils.compare_uvs(cube, first, "second")
        self.assertEqual((change.moved, round(change.drift, 5)), (list(range(6)), 0.5))
        self.assertEqual(cube.data.uv_layers.active.name, "UVMap")

    def test_several_are_one_layout_with_the_faces_numbered_on(self):
        cube, ball = self.cube(), self.ball()
        ball.location.x = 5
        before = UvUtils.get_uv_check([cube, ball])
        self.assertEqual(before.faces, 6 + len(ball.data.polygons))
        self.assertEqual(UvUtils.get_uv_check(ball).overlap().faces, [])
        self.assertTrue(max(before.overlap().faces) > 5, "they lie on one map, so on each other")
        with bpy.context.temp_override(active_object=cube, selected_editable_objects=[cube, ball]):
            bpy.ops.object.join()
        change = UvUtils.compare_uvs(cube, before)
        self.assertEqual((change.ok, change.matched), (True, "number"))

    def test_an_object_is_read_with_what_is_beneath_it_each_once(self):
        group, cube, ball = bpy.data.objects.new("group", None), self.cube(), self.ball()
        bpy.context.scene.collection.objects.link(group)
        cube.parent, ball.parent = group, cube
        ball.location.x = 5  # its place in the world is asked right after
        count = 6 + len(ball.data.polygons)
        for given in (group, cube, [ball, cube], [group, cube, ball, cube]):
            self.assertEqual(UvUtils.get_uv_check(given).faces, count)
        self.assertAlmostEqual(float(UvUtils.get_uv_check(group).points[..., 0].max()), 6.0, places=5)
        cube.data.uv_layers.new(name="Lightmap")
        self.assertFalse(UvUtils.get_uv_check(cube, "Lightmap").report().ok)
        self.assertTrue(UvDiagnostics.is_bakeable_lightmap(cube, "Lightmap"), "of its own mesh alone")

    def test_one_split_among_several_is_held_by_place(self):
        cube = self.cube()
        before = UvUtils.get_uv_check(cube)
        part = cube.copy()
        part.data = cube.data.copy()
        bpy.context.scene.collection.objects.link(part)
        for obj, gone in ((cube, slice(0, 2)), (part, slice(2, None))):
            mesh = bmesh.new()
            mesh.from_mesh(obj.data)
            bmesh.ops.delete(mesh, geom=mesh.faces[gone], context="FACES")
            mesh.to_mesh(obj.data)
            mesh.free()
        change = UvUtils.compare_uvs([cube, part], before)
        self.assertEqual((change.ok, change.matched, change.new), (True, "place", []))
        shifted(part, "UVMap", 0.1, [0])
        self.assertEqual(UvUtils.compare_uvs([cube, part], before).moved, [4])

    def test_a_mesh_without_the_set_has_no_uvs_in_it(self):
        cube, ball = self.cube(), self.ball()
        cube.data.uv_layers.new(name="second")
        report = UvUtils.get_uv_check([ball, cube], "second").report()
        self.assertEqual((report.mapped, report.unmapped), (6, list(range(len(ball.data.polygons)))))

    def test_what_has_no_layout_to_read(self):
        cube, empty = self.cube(), bpy.data.objects.new("empty", None)
        self.assertIsNone(UvUtils.get_uv_check(empty))
        self.assertIsNone(UvUtils.get_uv_check(cube, "gone"))
        for pair in ((cube, empty), (empty, cube)):
            with self.assertRaises(ValueError):
                UvUtils.compare_uvs(*pair)
        with self.assertRaises(ValueError):
            UvUtils.compare_uvs(cube, cube, "gone")


class TestWhatATrialIsTold(UvCheckCase):
    """``blendertk.Trial(..., keeps=["uvs"])``: a sentence of its own for each way a tool loses UVs."""

    def setUp(self):
        super().setUp()
        self.obj = self.cube()
        self.obj.data.uv_layers.new(name="second")
        self.cube().location.x = 9
        self.said = BlenderTrialHost.CHECKS["uvs"]([self.obj.name])

    def test_what_keeps_them_says_nothing(self):
        self.obj.name, self.obj.location.y = "other", 3
        self.assertEqual(self.said(), [])

    def test_a_face_that_moved_in_one_layer(self):
        shifted(self.obj, "second", 0.25)
        self.assertEqual([i.sentence for i in self.said()], ["second: 6 faces have other UVs than the original, by up to 0.25."])

    def test_a_layer_that_is_gone(self):
        self.obj.data.uv_layers.remove(self.obj.data.uv_layers["second"])
        self.assertEqual([i.sentence for i in self.said()], ["the UV map second is gone"])

    def test_faces_that_are_another_objects_now(self):
        one = self.obj.copy()
        one.data = self.obj.data.copy()
        bpy.context.scene.collection.objects.link(one)
        bpy.data.objects.remove(self.obj)
        self.assertEqual(self.said(), [])
        shifted(one, "UVMap", 0.25)
        self.assertEqual([i.sentence for i in self.said()], ["UVMap: 6 faces have other UVs than the original, by up to 0.25."])

    def test_an_object_that_is_gone_or_has_no_faces_left(self):
        mesh = bmesh.new()
        mesh.from_mesh(self.obj.data)
        bmesh.ops.delete(mesh, geom=mesh.faces[:], context="FACES")
        mesh.to_mesh(self.obj.data)
        mesh.free()
        self.assertEqual([i.sentence for i in self.said()], ["its UVs are gone"])
        bpy.data.objects.remove(self.obj)
        self.assertEqual([i.sentence for i in self.said()], ["its UVs are gone"])

    def test_faces_taken_off_an_object_are_asked_for_where_they_are(self):
        """Some of its faces go to a new object, and the UVs of those alone are ruined."""
        part = self.obj.copy()
        part.data = self.obj.data.copy()
        bpy.context.scene.collection.objects.link(part)
        for obj, gone in ((self.obj, slice(0, 2)), (part, slice(2, None))):
            mesh = bmesh.new()
            mesh.from_mesh(obj.data)
            bmesh.ops.delete(mesh, geom=mesh.faces[gone], context="FACES")
            mesh.to_mesh(obj.data)
            mesh.free()
        self.assertEqual(self.said(), [])
        shifted(part, "second", 0.25)
        self.assertEqual([i.sentence for i in self.said()], ["second: 2 faces have other UVs than the original, by up to 0.25."])

    def test_what_is_beneath_an_object_given_is_asked_of_too(self):
        group = bpy.data.objects.new("group", None)
        bpy.context.scene.collection.objects.link(group)
        self.obj.parent = group
        said = BlenderTrialHost.CHECKS["uvs"]([group.name])
        self.assertEqual(said(), [])
        self.obj.parent = None
        self.assertEqual(said(), [], "no longer beneath it, and still there")
        shifted(self.obj, "second", 0.25)
        self.assertEqual([i.sentence for i in said()], ["second: 6 faces have other UVs than the original, by up to 0.25."])

    def test_faces_that_went_to_a_given_object_that_had_no_uvs(self):
        bare = self.cube()
        bare.location.x = -9
        while bare.data.uv_layers:
            bare.data.uv_layers.remove(bare.data.uv_layers[0])
        said = BlenderTrialHost.CHECKS["uvs"]([bare.name, self.obj.name])
        EditUtils.combine_objects([bare, self.obj])
        self.assertEqual(said(), [])


if __name__ == "__main__":
    from run_tests import report_suite

    report_suite(__name__)
