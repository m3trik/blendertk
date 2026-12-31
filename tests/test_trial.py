# !/usr/bin/python
# coding=utf-8
"""``blendertk.Trial``: its scenes hold what they claim, a tool broken on purpose is caught, and the
standing list (``trials.py``) holds.

``TRIAL_TOOLS`` (tool names, commas between) limits the list to them; ``TRIAL_REPORT`` names a file each
report is added to. ``affected_tests.py`` sets both.

Run: blender --background --factory-startup --python blendertk/tests/test_trial.py
"""

import itertools
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for path in (HERE, REPO, os.path.join(os.path.dirname(REPO), "pythontk")):
    if path not in sys.path:
        sys.path.insert(0, path)

import bpy
import numpy as np
import pythontk as ptk
from mathutils import Matrix, Vector

import blendertk as btk
from blendertk.testing._trial_scenes import BlenderTrialScenes
from blendertk.testing.trial_host import BlenderTrialHost
from pythontk.testing._trial_stage import Conditions, Stage


class _WindowedApp:
    background = False

    def __getattr__(self, name):
        return getattr(bpy.app, name)


def windowed():
    """Blender as one with a window answers, for the block."""
    module = types.ModuleType("bpy")
    vars(module).update(vars(bpy), app=_WindowedApp())
    return mock.patch.dict(sys.modules, bpy=module)


whole = unittest.skipIf(os.environ.get("TRIAL_TOOLS"), "one tool's trial is asked")


@whole
class TestTheScenes(unittest.TestCase):
    """Each scene, read back with Blender's own data, holds the conditions it claims."""

    @staticmethod
    def _object(box):
        middle = np.mean([v.co for v in box.data.vertices], axis=0) * bpy.context.scene.unit_settings.scale_length
        own = (
            ("frozen", abs(box.rotation_euler.y) < 1e-6),
            ("mirrored", box.scale.x < 0),
            ("uneven", box.scale.y == 2),
            ("pivot off", np.abs(middle).max() > 1),
        )
        curves = {fc.data_path for fc in btk.CoreUtils.animating_fcurves(box)}
        fellow = bpy.data.objects.get("fellow")
        if bool(fellow) != bool(curves) or curves and {fc.data_path for fc in btk.CoreUtils.animating_fcurves(fellow)} != curves:
            raise AssertionError(f"{box.name}'s keys are its alone")
        held = (
            ("constrained", len(box.constraints)),
            ("keyed", "location" in curves),
            ("turning", "rotation_euler" in curves),
            ("locked", box.lock_rotation[0] and all(box.lock_location)),
        )
        kid = bpy.data.objects.get("kid")
        if kid and kid.parent != box:
            raise AssertionError(f"kid is not {box.name}'s child")
        turned = box.parent and box.parent.scale.x == 2
        return {
            "parent": "uneven group" if turned else "group" if box.parent else "none",
            "own": next((kind for kind, holds in own if holds), "plain"),
            "name": "digits" if box.name == "box.001" and "box" in bpy.data.objects else "unique",
            "held": next((kind for kind, holds in held if holds), "free"),
            "child": {"MESH": "mesh", "EMPTY": "locator"}[kid.type] if kid else "none",
        }

    @staticmethod
    def _mesh(box):
        mesh = box.data
        meters = bpy.context.scene.unit_settings.scale_length
        points = np.array([v.co for v in mesh.vertices]) * meters
        lengths = [np.linalg.norm(np.subtract(*points[list(e.vertices)])) for e in mesh.edges]
        areas = [f.area * meters**2 for f in mesh.polygons]
        used = np.bincount([mesh.loops[i].edge_index for f in mesh.polygons for i in f.loop_indices])
        faces = [f for f, area in zip(mesh.polygons, areas) if area > 1e-6]
        if any(np.ptp(points[list(f.vertices)] @ np.array(f.normal)) > 1e-4 for f in faces):
            raise AssertionError("a face is not flat")
        kinds = (
            ("no uvs", not mesh.uv_layers),
            ("two uv sets", len(mesh.uv_layers) == 2),
            ("locked normals", mesh.has_custom_normals),
            ("degenerate", min(lengths) < 1e-6 and min(areas) < 1e-6),
            ("ngon and hole", max(len(f.vertices) for f in mesh.polygons) > 4 and used.min() == 1),
        )
        made = {"ARMATURE": "skin", "TRIANGULATE": "live"}
        history = [made[modifier.type] for modifier in box.modifiers] + ["blend shape"] * bool(mesh.shape_keys)
        return {
            "data": "instance" if mesh.users > 1 else "own",
            "mesh": next((kind for kind, holds in kinds if holds), "cube"),
            "shading": "per face" if len({f.material_index for f in mesh.polygons}) == 2 else "one",
            "history": history[0] if history else "none",
        }

    @staticmethod
    def _around(box, given):
        scene, layers = bpy.context.scene, bpy.context.view_layer.layer_collection.children
        home = layers.get("layer")
        shown = (
            ("excluded collection", home and home.exclude and box.name in home.collection.objects),
            ("layer", home and home.collection.hide_select and box.name in home.collection.objects),
            ("hidden in the viewport", box.hide_viewport),
            ("hidden", box.name in bpy.context.view_layer.objects and box.hide_get()),
        )
        return {
            "shown": next((kind for kind, holds in shown if holds), "yes"),
            "unit": {1.0: "m", 0.01: "cm"}[round(scene.unit_settings.scale_length, 4)],
            "time": str(scene.frame_current),
            "autokey": "on" if scene.tool_settings.use_keyframe_insert_auto else "off",
            "count": "two" if len(given) == 2 else "one",
        }

    def test_each_holds_its_conditions(self):
        for scene in btk.Trial.scenes():
            given = btk.Trial.scene(**scene)
            box = bpy.data.objects[given[0]]
            self.assertEqual({**self._object(box), **self._mesh(box), **self._around(box, given)}, scene)

    def test_every_two_conditions_that_can_meet_do(self):
        scenes = btk.Trial.scenes()
        held = {pair for scene in scenes for pair in itertools.combinations(scene.items(), 2)}
        apart = [pair for pair, _ in BlenderTrialHost.IMPOSSIBLE]
        for (a, some), (b, others) in itertools.combinations(BlenderTrialHost.CONDITIONS.items(), 2):
            for x, y in itertools.product(some, others):
                if {a: x, b: y} not in apart:
                    self.assertIn(((a, x), (b, y)), held)

    def test_the_ones_beside_the_pairs(self):
        def given(**conditions):
            return [bpy.data.objects.get(name) for name in btk.Trial.scene(**conditions)]

        self.assertEqual(given(given="nothing"), [])
        self.assertEqual(given(given="edit mode")[0].mode, "EDIT")
        self.assertEqual(sum(face.select for face in bpy.data.objects["box"].data.polygons), 4)
        self.assertEqual([child.name for child in given(given="a group")[0].children], ["box"])
        self.assertEqual(given(given="a camera too")[1].type, "CAMERA")
        self.assertEqual(given(given="a name that is gone"), [None])
        self.assertGreater(len(given(mesh="dense")[0].data.polygons), 20000)
        self.assertIsNotNone(given(file="linked library")[0].library)
        self.assertEqual(len(given(motion="NLA")[0].animation_data.nla_tracks), 1)
        rides = given(motion="IK switch")[0].constraints[0]
        self.assertEqual((rides.type, rides.subtarget), ("CHILD_OF", "leg1"))
        self.assertEqual([hold.type for hold in rides.target.pose.bones["leg1"].constraints], ["IK"])
        hold = given(motion="IK switch")[0].constraints[0]
        plant = hold.target.pose.bones[hold.subtarget].constraints["IK"]
        weights = []
        for frame in (4, 7):
            bpy.context.scene.frame_set(frame)
            weights.append(plant.influence)
        self.assertEqual((plant.target.name, weights), ("foot", [1, 0]))

    def test_a_person_s_scene_is_refused_and_stays(self):
        """A person's Blender has a window: only one of the tooling's own runs without."""
        for work in ("their own", "in a scene of ours", "in one of ours, saved"):
            bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
            if work != "their own":
                btk.Trial.scene()
            if work.endswith("saved"):
                path = ptk.TempArtifacts("blendertk_trial", policy="session").path(extension=".blend")
                bpy.ops.wm.save_as_mainfile(filepath=path)
            bpy.context.scene.collection.objects.link(bpy.data.objects.new("work", None))
            bpy.ops.ed.undo_push(message="work")  # what makes a file one with changes to save
            with windowed():
                for start in (btk.Trial.scene, btk.Trial(lambda objects: None).run):
                    with self.assertRaisesRegex(RuntimeError, "holds work"):
                        start()
                    self.assertIn("work", bpy.data.objects, work)
        self.assertFalse(BlenderTrialScenes().holds_work())

    def test_a_run_takes_a_window_s_empty_scene(self):
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        with windowed():
            host = BlenderTrialHost()
            with host.session():  # each scene of it replaces the last, changed or not
                for _ in range(2):
                    host.build(Conditions(host).plain)
                    bpy.ops.ed.undo_push(message="a tool")

    def test_what_a_tool_does_is_read(self):
        """Each of these an object, its mesh or what they are made with could lose, no point of it moved."""

        def of(name):
            return bpy.data.objects[name]

        def moved(curve):
            curve.keyframe_points[0].handle_right.y += 1

        edits = {
            "the material of a face": ({"shading": "per face"}, lambda: setattr(of("box").data.polygons[12], "material_index", 0)),
            "a flat face": ({}, lambda: setattr(of("box").data.polygons[3], "use_smooth", not of("box").data.polygons[3].use_smooth)),
            "a seam": ({}, lambda: setattr(of("box").data.edges[3], "use_seam", True)),
            "a crease": ({}, lambda: of("box").data.edge_creases_ensure().data.foreach_set("value", [0.5] * len(of("box").data.edges))),
            "a custom property": ({}, lambda: of("box").__setitem__("kept", 2)),
            "a weight": ({"history": "skin"}, lambda: of("box").vertex_groups[0].add([2], 0.5, "REPLACE")),
            "a modifier": ({"history": "live"}, lambda: setattr(of("box").modifiers[0], "min_vertices", 5)),
            "a constraint": ({"held": "constrained"}, lambda: setattr(of("box").constraints[0], "use_x", False)),
            "a blend shape": ({"history": "blend shape", "time": "1"}, lambda: setattr(of("box").data.shape_keys.key_blocks[1], "slider_max", 2)),
            "a handle": ({"held": "keyed"}, lambda: moved(btk.CoreUtils.animating_fcurves(of("box"))[0])),
            "a parent's inverse": ({"child": "mesh"}, lambda: setattr(of("kid").matrix_parent_inverse, "translation", (1, 0, 0))),
            "a value of a material": ({}, lambda: setattr(
                btk.CoreUtils.node_tree_of(bpy.data.materials[0]).nodes["Principled BSDF"].inputs["Roughness"], "default_value", 0.1)),
            "a bone at rest": ({"history": "skin"}, lambda: setattr(of("rig").data.bones[0], "use_deform", False)),
            "a collection put back in view": ({"shown": "excluded collection"}, lambda: setattr(
                bpy.context.view_layer.layer_collection.children["layer"], "exclude", False)),
            "a tool's setting": ({}, lambda: setattr(bpy.context.scene.tool_settings, "use_snap", True)),
            "the UV map tools work on": ({"mesh": "two uv sets"}, lambda: setattr(
                of("box").data.uv_layers, "active_index", 1 - of("box").data.uv_layers.active_index)),
            "the UV map a render takes": ({"mesh": "two uv sets"}, lambda: setattr(next(
                layer for layer in of("box").data.uv_layers if not layer.active_render), "active_render", True)),
            "the color an export takes": ({"mesh": "two uv sets"}, lambda: setattr(
                of("box").data.color_attributes, "default_color_name", "")),
            "a hidden face": ({}, lambda: setattr(of("box").data.polygons[3], "hide", True)),
            "what a blend shape is measured from": ({"history": "blend shape", "time": "1"}, lambda: setattr(
                of("box").data.shape_keys.key_blocks[0], "relative_key", of("box").data.shape_keys.key_blocks[1])),
            "a light": ({}, lambda: setattr(bpy.data.lights["lamp"], "energy", 5)),
        }  # fmt: skip
        for what, (scene, edit) in edits.items():
            btk.Trial.scene(**scene)
            of("box")["kept"] = 1
            if "lamp" not in bpy.data.lights:
                bpy.data.lights.new("lamp", "POINT")
            stage = Stage(BlenderTrialHost())
            stage.before = stage.host.read()
            with self.subTest(what):
                self.assertEqual(stage.changed(stage.host.read()), [])
                edit()
                self.assertTrue(stage.changed(stage.host.read()))

    def test_a_group_is_asked_for_what_it_holds(self):
        for check, edit in {
            "shape": lambda mesh: mesh.transform(Matrix.Diagonal((4, 1, 1, 1))),
            "uvs": lambda mesh: mesh.uv_layers[0].uv.foreach_set("vector", [0.5] * 2 * len(mesh.loops)),
            "surface": lambda mesh: mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons)),
        }.items():
            given = btk.Trial.scene(given="a group")
            mesh = bpy.data.objects["box"].data
            mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
            after = BlenderTrialHost.CHECKS[check](given, None)
            with self.subTest(check):
                self.assertEqual(after(), [])
                edit(mesh)
                mesh.update()
                self.assertTrue(after())

    def test_one_undo_is_a_person_s(self):
        """The last step a tool made is taken back, and nothing where it made none."""

        def steps(count, late=False):
            def tool(objects):
                for i in range(count):
                    objects[0].location.z += 1
                    btk.CoreUtils.undo_push("a step")
                objects[0].location.z += late

            return tool

        host = BlenderTrialHost()
        given = host.build(Conditions(host).plain)
        at = bpy.data.objects["box"].location.z
        raw = lambda objects: (setattr(objects[0], "hide_render", True), bpy.ops.ed.undo_push(message="its own"))  # noqa: E731
        for tool, left in ((steps(1), 0), (steps(0), 0), (steps(2), 1), (raw, 0), (steps(1), 0), (steps(0, late=True), 1)):
            host.act(tool, given)
            host.undo()
            box = bpy.data.objects["box"]
            self.assertEqual((round(box.location.z - at, 4), box.hide_render), (left, False))
            if left:
                given = host.build(Conditions(host).plain)

    def test_what_a_tool_does_to_a_mesh_is_read(self):
        """Its faces' winding, its normals, which edges are sharp, where its UVs and what its colors are."""

        def sharpen(mesh, edge):
            mesh.edges.foreach_set("use_edge_sharp", [i == edge for i in range(len(mesh.edges))])

        def turn(mesh):
            mesh.normals_split_custom_set([(1, 0, 0) if i == 5 else (0, 0, 0) for i in range(len(mesh.loops))])

        edits = {
            "winding": lambda mesh: mesh.flip_normals(),
            "normals": turn,
            "edges": lambda mesh: sharpen(mesh, 7),
            "uvs": lambda mesh: setattr(mesh.uv_layers[1].uv[3], "vector", (0.1, 0.9)),
            "colors": lambda mesh: setattr(mesh.color_attributes[0].data[5], "color", (0, 0, 1, 1)),
        }
        for what, edit in edits.items():
            btk.Trial.scene(mesh="two uv sets")
            mesh = bpy.data.objects["box"].data
            sharpen(mesh, 3)  # one before and one after: a count tells nothing
            kind = "facing" if what == "normals" else "mesh"
            before, again = (repr(BlenderTrialHost().read()[kind, "box"]) for _ in range(2))
            edit(mesh)
            with self.subTest(what):
                self.assertEqual(again, before)
                self.assertNotEqual(repr(BlenderTrialHost().read()[kind, "box"]), before)


@whole
class TestTheTrial(unittest.TestCase):
    """A tool broken on purpose is caught with its cause; one that does nothing is not."""

    @staticmethod
    def _raises(objects):
        for obj in filter(None, objects):
            obj.select_set(True)

    @staticmethod
    def _moves_another(objects):
        bpy.data.objects["bystander"].location.x += 1

    @staticmethod
    def _bends(objects):
        for obj in filter(None, objects):
            if obj.type == "MESH" and obj.mode == "OBJECT":
                obj.data.vertices[3].co.z += 1 / bpy.context.scene.unit_settings.scale_length

    @staticmethod
    def _writes_over_keys(objects):
        """Its points stay where they are while its place moves: its keys keep the old place, and the
        points of its linked duplicate go."""
        for obj in filter(None, objects):
            if obj.type == "MESH" and obj.mode == "OBJECT":
                obj.location.x += 1
                obj.data.transform(Matrix.Translation(-(obj.matrix_basis.to_3x3().inverted() @ Vector((1, 0, 0)))))

    @staticmethod
    def _copies_the_keys(objects):
        """Its copy plays the keys of its source, and falls back on it."""
        for obj in filter(None, objects):
            new = obj.copy()
            new.location.x += 9 / bpy.context.scene.unit_settings.scale_length
            bpy.context.scene.collection.objects.link(new)

    @staticmethod
    def _plays_late(objects):
        for curve in btk.AnimUtils.get_fcurves(list(filter(None, objects))):
            for key in curve.keyframe_points:
                key.co_ui.x += 1

    @staticmethod
    def _takes_two_steps(objects):
        for hidden in (True, False):
            for obj in filter(None, objects):
                obj.hide_render, obj.show_name = hidden, not hidden
            btk.CoreUtils.undo_push("half way")

    @staticmethod
    def _takes_no_step(objects):
        for obj in filter(None, objects):
            obj.hide_render = True

    @staticmethod
    def _reads_the_unit_wrong(objects):
        for obj in filter(None, objects):
            new = bpy.data.objects.new("new", bpy.data.objects["bystander"].data)
            new.location = obj.matrix_basis.translation
            new.location.x += 1
            bpy.context.scene.collection.objects.link(new)

    def test_each_question_catches_its_fault(self):
        broken = {
            self._raises: ("trial.raised", "shown=excluded collection"),
            self._moves_another: ("trial.others", "a plain scene"),
            self._bends: ("trial.shape", "a plain scene"),
            self._writes_over_keys: ("trial.shape", "held=keyed"),
            self._copies_the_keys: ("trial.shape", "held=keyed"),
            self._plays_late: ("trial.motion", "held=keyed"),
            self._takes_two_steps: ("trial.undo", "a plain scene"),
            self._takes_no_step: ("trial.undo", "a plain scene"),
            self._reads_the_unit_wrong: ("trial.alike", "unit=cm"),
        }
        steps = (self._takes_two_steps, self._takes_no_step)
        trials = [
            btk.Trial(tool if tool in steps else btk.CoreUtils.undoable(tool), keeps=["shape", "motion"]) for tool in broken
        ]
        reports = btk.Trial.run_all([*trials, btk.Trial(lambda objects: None, keeps=["shape", "motion"])])
        for report, expected in zip(reports, broken.values()):
            with self.subTest(tool=report.name):
                self.assertTrue([i for i in report.issues if (i.code, i.location) == expected], f"\n{report}")
        shown = {tool: [(i.code, i.location) for i in report.issues] for tool, report in zip(broken, reports)}
        for where in ("data=instance", "held=constrained"):
            self.assertIn(("trial.shape", where), shown[self._writes_over_keys])
        self.assertIn(("trial.others", "held=keyed"), shown[self._plays_late])
        self.assertEqual(reports[-1].issues, [])


class TestStandingList(unittest.TestCase):
    def test_each_tool(self):
        from trials import TRIALS

        named = [name for name in os.environ.get("TRIAL_TOOLS", "").split(",") if name]
        self.assertLessEqual(set(named), {t.name for t in TRIALS}, "not in the list")
        for report in btk.Trial.run_all([t for t in TRIALS if not named or t.name in named], slow=bool(named)):
            if os.environ.get("TRIAL_REPORT"):
                with open(os.environ["TRIAL_REPORT"], "a", encoding="utf-8") as file:
                    print(report, file=file)
            with self.subTest(tool=report.name):
                self.assertTrue(report.ok, f"\n{report}")


if __name__ == "__main__":
    from run_tests import report_suite

    report_suite(__name__)
