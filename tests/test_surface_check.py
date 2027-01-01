# !/usr/bin/python
# coding=utf-8
"""``Components.get_surface_check`` / ``compare_surface``: Blender hands ``ptk.SurfaceCheck`` what it draws,
and the tools that claim to keep a look keep it. What the check itself says is pythontk's to prove
(``pythontk/tests/test_surface_check.py``). Maya's half: ``mayatk/tests/test_surface_check.py``.

Run: blender --background --factory-startup --python blendertk/tests/test_surface_check.py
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
from mathutils import Matrix

from blendertk.edit_utils._edit_utils import EditUtils
from blendertk.edit_utils.components import Components
from blendertk.testing.trial_host import BlenderTrialHost
from blendertk.xform_utils._xform_utils import XformUtils


def part(name="part", scale=(1, 1, 1), at=(3, 1, 2)):
    """Two shells as one mesh, moved, turned and scaled: a box and a tube, shaded smooth, hard by angle, a
    few normals of its own, a color that runs over it (by vertex) and one a face, some see-through."""
    build = bmesh.new()
    bmesh.ops.create_cube(build, size=4)
    bmesh.ops.subdivide_edges(build, edges=build.edges[:], cuts=1, use_grid_fill=True)
    tube = bmesh.ops.create_cone(build, cap_ends=True, segments=12, radius1=1, radius2=1, depth=3)["verts"]
    bmesh.ops.translate(build, verts=tube, vec=(0, 0, 5))
    mesh = bpy.data.meshes.new(name)
    for face in build.faces:
        face.smooth = True
    for edge in build.edges:
        edge.smooth = not (len(edge.link_faces) == 2 and edge.calc_face_angle() > 0.55)
    build.to_mesh(mesh)
    build.free()
    normals = np.zeros((len(mesh.loops), 3), dtype=np.float32)
    normals[4:8] = (0.2, 0.3, 0.9)  # zero leaves a corner its own
    mesh.normals_split_custom_set(normals.tolist())
    ramp = mesh.color_attributes.new("ao", "FLOAT_COLOR", "POINT")
    ramp.data.foreach_set("color", [n for v in mesh.vertices for n in (*[(v.co.z + 2) / 8.5] * 3, 1)])
    zones = mesh.color_attributes.new("mask", "BYTE_COLOR", "CORNER")
    colors = ((0.1, 0.8, 0.3, 0.5), (0.9, 0.2, 0.1, 1))
    zones.data.foreach_set("color_srgb", [n for f in mesh.polygons for _ in f.loop_indices for n in colors[f.index % 2]])
    obj = bpy.data.objects.new(name, mesh)
    obj.location, obj.rotation_euler, obj.scale = at, (0.3, 0.6, 0.2), scale
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def codes(report):
    return [(issue.code[8:], issue.location) for issue in report.issues]


class SurfaceCase(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.part = part()
        self.before = Components.get_surface_check(self.part)

    def said(self, limits=None, objects=None, original=None):
        bpy.context.view_layer.update()
        return Components.compare_surface(objects or self.part, original or self.before, limits)

    def assertKept(self, report, matched="number"):
        self.assertEqual([], codes(report), str(report))
        self.assertEqual(matched, report.matched)


class TestWhatKeepsALook(SurfaceCase):
    def test_a_freeze(self):
        for scale in ((1, 1, 1), (-1, 1, 1), (2, 0.5, 1), (-2, 0.5, 1)):
            with self.subTest(scale=scale):
                obj = part("turned", scale)
                before = Components.get_surface_check(obj)
                XformUtils.freeze_transforms([obj])
                bpy.context.view_layer.update()
                report = Components.compare_surface(obj, before)
                self.assertKept(report)
                self.assertLess(report.strays[0].worst, 0.05)

    def test_the_parts_apart_and_together_again(self):
        parts = [self.part, *EditUtils.separate_objects([self.part])]
        self.assertEqual(2, len(parts))
        self.assertKept(self.said(objects=parts), "place")
        self.assertKept(self.said(objects=[EditUtils.combine_objects(parts)]), "place")

    def test_a_copy(self):
        copy = self.part.copy()
        copy.data = self.part.data.copy()
        bpy.context.scene.collection.objects.link(copy)
        self.assertKept(self.said(objects=copy))

    def test_combined_however_each_is_scaled(self):
        """Bug: a mirrored object came out inside out, and one scaled unevenly had normals of its own turned.
        Fixed: 2026-12-23"""
        for scale in ((-1, 1, 1), (1, 1, 1), (-1, 2, 0.5)):
            with self.subTest(scale=scale):
                first, other = part("first"), part("other", scale, (15, 0, 0))
                before = Components.get_surface_check([first, other])
                shape = Components.get_shape_check([first, other])
                both = EditUtils.combine_objects([first, other])
                self.assertKept(self.said(ptk.SurfaceLimits(normals=8), [both], before))
                self.assertEqual([], Components.compare_shape([both], shape).turned)

    def test_cut_with_normals_of_its_own(self):
        """Bug: those beside the cut turned by up to 90 degrees. Fixed: 2026-12-23"""
        EditUtils.cut_along_axis([self.part], axis="x", amount=3)
        report = self.said()
        self.assertKept(report, "place")


class TestWhatLosesIt(SurfaceCase):
    def test_an_edge_softened(self):
        mesh = self.part.data
        edge = next(e for e in mesh.edges if e.use_edge_sharp)
        edge.use_edge_sharp = False
        report = self.said()
        self.assertEqual([("normals", None), ("lines", "hard")], codes(report))
        self.assertEqual([tuple(sorted(edge.vertices))], report.lines[0].lost)

    def test_a_face_shaded_flat_has_hard_edges(self):
        """Marked by no edge: Blender draws the face so. A border is neither."""
        self.part.data.polygons[6].use_smooth = False
        report = self.said()
        self.assertIn(("lines", "hard"), codes(report))
        self.assertTrue(report.lines[0].new)
        self.assertLessEqual(len(report.lines[0].new), 4)

    def test_a_cut_through_a_flat_face_is_no_hard_edge(self):
        """It shows nothing and nobody marked it (a Triangulate modifier's moves as the mesh turns); one that
        is marked counts."""
        bpy.ops.mesh.primitive_cube_add()
        box = bpy.context.object
        before = Components.get_surface_check(box)
        box.modifiers.new("cut", "TRIANGULATE")
        self.assertKept(self.said(objects=box, original=before), "place")
        bpy.ops.object.modifier_apply(modifier="cut")
        for edge in box.data.edges:
            a, b = (box.data.vertices[v].co for v in edge.vertices)
            edge.use_edge_sharp = (a - b).length > 2.1
        report = self.said(objects=box, original=before)
        self.assertEqual([("lines", "hard")], codes(report))
        self.assertEqual(6, len(report.lines[0].new))

    def test_turned_with_a_face_of_no_width(self):
        """Such a face has no direction, whichever way Blender says: its edges stay what they were."""
        mesh = bpy.data.meshes.new("sliver")
        spots = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0), (0, -2, 0), (2, -2, 0)]
        mesh.from_pydata(spots, [], [(0, 2, 3, 4), (0, 1, 2), (5, 6, 2, 1, 0)])
        flat = bpy.data.objects.new("sliver", mesh)
        bpy.context.collection.objects.link(flat)
        before = Components.get_surface_check(flat)
        turn = Matrix.Rotation(0.7, 4, "X")
        mesh.transform(turn)
        flat.matrix_world = turn.inverted()
        bpy.context.view_layer.update()
        self.assertKept(self.said(objects=flat, original=before))

    def test_normals_of_its_own_dropped(self):
        self.part.data.attributes.remove(self.part.data.attributes["custom_normal"])
        report = self.said()
        self.assertEqual([("normals", None)], codes(report))
        self.assertEqual([1], report.strays[0].faces)

    def test_turned_over(self):
        self.part.data.flip_normals()
        report = self.said()
        self.assertIn(("normals", None), codes(report))
        self.assertAlmostEqual(180, report.strays[0].worst, places=1)

    def test_colors(self):
        """By corner and by vertex, in linear light."""
        for loop in self.part.data.polygons[7].loop_indices:
            painted = self.part.data.color_attributes["mask"].data[loop]
            painted.color = (*painted.color[:2], painted.color[2] + 0.04, 1)
        report = self.said()
        self.assertEqual([("values", "mask")], codes(report))
        stray = next(s for s in report.strays if s.name == "mask")
        self.assertEqual([7], stray.faces)
        self.assertAlmostEqual(0.04, stray.worst, delta=0.004)
        self.part.data.color_attributes["ao"].data[0].color = (0, 1, 0, 1)
        self.assertEqual([("values", "mask"), ("values", "ao")], sorted(codes(self.said()), key=lambda c: c[1] == "ao"))

    def test_an_attribute_gone_and_one_named_otherwise(self):
        colors = self.part.data.color_attributes
        colors.remove(colors["ao"])
        colors["mask"].name = "Color"
        report = self.said()
        self.assertEqual({("missing", "ao"), ("missing", "mask")}, set(codes(report)))
        self.assertEqual(["Color"], report.added)

    def test_faces_cut_anew_shade_otherwise(self):
        """Blender weighs a computed normal by the faces round it: what else it carries stays."""
        EditUtils.triangulate([self.part])
        report = self.said()
        self.assertLessEqual({code for code, _ in codes(report)}, {"normals"}, report)
        self.assertTrue(report.same)


class TestTheReading(SurfaceCase):
    def test_it_is_read_as_it_is_drawn(self):
        """Modifiers applied, facing out under a mirroring transform; the triangles are those
        ``get_world_triangles`` gives."""
        mirrored = part("mirrored", (-1, 1, 1))
        array = mirrored.modifiers.new("array", "ARRAY")
        array.count = 2
        bpy.context.view_layer.update()
        for obj, times in ((self.part, 1), (mirrored, 2)):
            reading = Components.get_surface_check(obj).reading
            points, triangles, faces = Components.get_world_triangles(obj)
            self.assertEqual(times * len(self.before.reading.points), len(triangles))
            np.testing.assert_array_equal(triangles, reading.vertices)
            np.testing.assert_array_equal(faces, reading.of_face)
            np.testing.assert_allclose(points[triangles], reading.points, atol=1e-5)
            ways = ptk.SurfacePins.looks(reading.points)
            agree = np.einsum("nk,nk->n", ways, reading.normals.mean(axis=1)) > 0
            self.assertGreater(agree.mean(), 0.9, obj.name)

    def test_in_edit_mode_with_the_edits_made_there(self):
        bpy.context.view_layer.objects.active = self.part
        meshes = len(bpy.data.meshes)
        bpy.ops.object.mode_set(mode="EDIT")
        self.assertKept(self.said())
        edited = bmesh.from_edit_mesh(self.part.data)
        next(edge for edge in edited.edges if not edge.smooth).smooth = True
        self.assertIn(("lines", "hard"), codes(self.said()))
        self.assertEqual(("EDIT", meshes), (self.part.mode, len(bpy.data.meshes)))

    def test_several_are_read_as_one(self):
        other = part("other", at=(30, 0, 0))
        one, both = (Components.get_surface_check(given).reading for given in (self.part, [self.part, other]))
        self.assertEqual(2 * len(one.points), len(both.points))
        self.assertEqual(2 * len(one.lines["hard"]), len(both.lines["hard"]))
        self.assertEqual(2 * (one.of_face.max() + 1), both.of_face.max() + 1)
        self.assertEqual(2 * (one.vertices.max() + 1), both.vertices.max() + 1)

    def test_what_no_view_shows_is_read_as_it_would_be_drawn(self):
        """Blender works out no constraint and no modifier of what is hidden: hiding it is no turn of its normals."""
        target = bpy.data.objects.new("target", None)
        target.rotation_euler = (0.4, 0, 1)
        bpy.context.scene.collection.objects.link(target)
        self.part.constraints.new("COPY_ROTATION").target = target
        self.part.modifiers.new("array", "ARRAY").count = 2
        bpy.context.view_layer.update()
        before, shape = Components.get_surface_check(self.part), Components.get_shape_check(self.part)
        apart = bpy.data.collections.new("apart")
        bpy.context.scene.collection.children.link(apart)

        def exclude():
            self.part.hide_viewport = False
            bpy.context.scene.collection.objects.unlink(self.part)
            apart.objects.link(self.part)
            bpy.context.view_layer.layer_collection.children["apart"].exclude = True

        for hide in (lambda: setattr(self.part, "hide_viewport", True), exclude):
            hide()
            flags = self.part.hide_viewport, self.part.users_collection
            self.assertKept(self.said(original=before))
            self.assertTrue(Components.compare_shape(self.part, shape).ok)
            self.part.modifiers["array"].count = 3  # what is edited while it is hidden is read too
            self.assertIn(("new", None), codes(self.said(original=before)))
            self.part.modifiers["array"].count = 2
            self.assertEqual(flags, (self.part.hide_viewport, self.part.users_collection))
            self.assertFalse(self.part.visible_get())

    def test_what_is_beneath_it_is_read_with_it(self):
        """As the Maya twin does: an Empty for all it holds, each once however many times it is named."""
        group, child = bpy.data.objects.new("group", None), part("child", at=(30, 0, 0))
        bpy.context.scene.collection.objects.link(group)
        self.part.parent, child.parent = group, self.part
        self.part.matrix_parent_inverse, child.matrix_parent_inverse = Matrix(), self.part.matrix_world.inverted()
        bpy.context.view_layer.update()
        both = Components.get_surface_check([self.part, child]).reading
        self.assertEqual(2 * len(self.before.reading.points), len(both.points))
        for given in (group, [group, child], self.part, "group"):
            held = Components.get_surface_check(given)
            self.assertIsNotNone(held, given)
            np.testing.assert_array_equal(both.vertices, held.reading.vertices)
            np.testing.assert_array_equal(both.points, held.reading.points)
        self.assertKept(self.said(objects=group, original=held))

    def test_the_material_of_each_face_by_its_name(self):
        """Not by its slot; the object's own where the slot is linked to it; an index past the last is the last's."""
        tile, wood = (bpy.data.materials.new(name) for name in ("tile", "wood"))
        mesh = self.part.data
        self.assertEqual({""}, set(self.before.reading.materials))
        for material in (tile, wood, tile):
            mesh.materials.append(material)
        half = [face.index % 2 for face in mesh.polygons]
        mesh.polygons.foreach_set("material_index", half)
        self.assertEqual([("materials", None)], codes(self.said()))
        before = Components.get_surface_check(self.part)
        mesh.materials[0], mesh.materials[1] = wood, tile
        self.assertEqual([("materials", None)], codes(self.said(original=before)))
        for third in (2, 99):
            mesh.polygons.foreach_set("material_index", [0 if number else third for number in half])
            self.assertKept(self.said(original=before))
        self.part.material_slots[0].link = "OBJECT"
        self.part.material_slots[0].material = tile
        self.assertIn("tile, where the original has wood", str(self.said(original=before)))
        self.part.material_slots[0].material = None
        self.assertEqual([("materials", None)], codes(self.said(original=before)))
        self.part.material_slots[0].material = wood
        mesh.polygons[1].material_index = 1
        report = self.said(original=before)
        self.assertEqual([("materials", None)], codes(report))
        self.assertEqual([1], next(stray for stray in report.strays if stray.kind == "materials").faces)

    def test_a_soft_normal_that_is_rounding_is_no_fault_and_one_of_its_own_is(self):
        """At two vertices in one place, which an edge joins, Blender weighs it by an angle that is none."""
        for own in (False, True):
            build = bmesh.new()
            bmesh.ops.create_cube(build, size=2)
            for face in build.faces:
                face.smooth = True
            build.verts.ensure_lookup_table()
            one, other = build.verts[0].link_edges[0].verts
            one.co = other.co + (one.co - other.co).normalized() * 1e-7
            mesh, vertex = bpy.data.meshes.new("box"), one.index
            build.to_mesh(mesh)
            build.free()
            if own:
                mesh.normals_split_custom_set([(0.3, 0.4, 0.86) if c.vertex_index == vertex else (0, 0, 0) for c in mesh.loops])
            box = bpy.data.objects.new("box", mesh)
            box.location, box.rotation_euler, box.scale = (3.3, 4.1, 5.7), (0.7, 0.3, 1.1), (1.7, 1.7, 1.7)
            bpy.context.scene.collection.objects.link(box)
            bpy.context.view_layer.update()
            before = Components.get_surface_check(box)
            held = before.reading.locked
            self.assertEqual({vertex} if own else set(), set(before.reading.vertices[held].tolist() if own else []))
            self.assertEqual(own, held is not None)
            XformUtils.freeze_transforms([box])
            self.assertKept(self.said(objects=box, original=before))
            if own:
                mesh = box.data
                mesh.normals_split_custom_set([(0.6, 0.4, 0.86) if c.vertex_index == vertex else (0, 0, 0) for c in mesh.loops])
                self.assertEqual([("normals", None)], codes(self.said(objects=box, original=before)))

    def test_what_has_no_surface(self):
        empty = bpy.data.objects.new("empty", bpy.data.meshes.new("empty"))
        bpy.context.scene.collection.objects.link(empty)
        self.assertIsNone(Components.get_surface_check(empty))
        self.assertIsNone(Components.get_surface_check(None))
        for original in (empty, None):
            with self.assertRaises(ValueError):
                Components.compare_surface(self.part, original)
        self.assertEqual([("unmatched", None)], codes(self.said(objects=[empty])))


class TestWhatATrialIsTold(SurfaceCase):
    """``blendertk.Trial(..., keeps=["surface"])``."""

    def setUp(self):
        super().setUp()
        self.bystander = part("bystander", at=(99, 0, 0))
        self.told = BlenderTrialHost.CHECKS["surface"]([self.part.name])

    def test_what_keeps_it_says_nothing(self):
        self.part.name = "other"
        self.part.location.z += 3
        self.assertEqual([], self.told())

    def test_what_loses_it_says_what_and_the_limits_are_the_callers(self):
        loose = BlenderTrialHost.CHECKS["surface"]([self.part.name], ptk.SurfaceLimits(normals=None, lines=100))
        for edge in self.part.data.edges:
            edge.use_edge_sharp = False
        said = self.told()
        self.assertEqual(2, len(said))
        self.assertIn("shaded otherwise", said[0].message)
        self.assertEqual(("surface.lines", "hard"), (said[1].code, said[1].location))
        self.assertEqual([], loose())

    def test_faces_that_are_others_now(self):
        """Apart, then with more made beside them; and several given made one."""
        parts = [self.part, *EditUtils.separate_objects([self.part])]
        part("more", at=(0, 40, 0))
        self.assertEqual([], self.told())
        said = BlenderTrialHost.CHECKS["surface"]([obj.name for obj in parts])
        whole = EditUtils.combine_objects(parts)
        self.assertEqual([], said())
        bpy.data.objects.remove(whole)
        self.assertEqual(["surface.unmatched"], [issue.code for issue in said()])

    def test_what_another_holds_of_it_now(self):
        """Half of its faces are a new object's: what it still has is as it was, and what they carry is asked."""
        parts = EditUtils.separate_objects([self.part])
        self.assertEqual([], self.told())
        other = next(obj for obj in parts if obj != self.part)
        for color in other.data.color_attributes.active_color.data:
            color.color = (0, 0, 0, 1)
        self.assertEqual(["surface.values"], [issue.code for issue in self.told()])

    def test_what_is_no_mesh_has_no_look_to_lose(self):
        empty = bpy.data.objects.new("empty", None)
        bpy.context.scene.collection.objects.link(empty)
        self.assertEqual([], BlenderTrialHost.CHECKS["surface"]([empty.name])())
        self.assertEqual([], BlenderTrialHost.CHECKS["surface"]([])())


if __name__ == "__main__":
    from run_tests import report_suite

    report_suite(__name__)
