# !/usr/bin/python
# coding=utf-8
"""``ShadowPreview`` (``rig_utils/shadow_rig/shadow_preview.py``), the device-free half.

``--background`` has no GPU backend, so the overlay's shader can neither
compile nor draw here. What runs is everything AROUND it: the assembled
fragment source (the shared body behind Blender's texel hook), the frame math
that turns the contact empty's matrix into the world-space frame the shader
takes, the headless refusal, the plane-side contract (visibility borrowed and
handed back, the export record unchanged), the ``"shadow_preview"``
export stager, and the files a preview must not reach. The preview is
``attach``'s own, on an overlay that says it started (:func:`_drawable`). The
compiled shader and the drawn pixels are ``shadow_preview_gui_check.py``'s,
which needs a windowed Blender.

Run (fresh instance, never an existing session)::

    blender --background --factory-startup --python blendertk/tests/test_shadow_preview.py
"""

import math
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pythontk as ptk  # noqa: E402
from blendertk.core_utils.script_job_manager import ScriptJobManager  # noqa: E402
from blendertk.env_utils.fbx_utils import FbxUtils  # noqa: E402
from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview  # noqa: E402
from blendertk.rig_utils.shadow_rig import ShadowRig  # noqa: E402
from blendertk.env_utils._env_utils import EnvUtils  # noqa: E402

# The rigs here are built in an unsaved file, which has no project of its own
# (the rig never falls back to temp): give the run a throwaway one.
_workspace_store = ptk.TempArtifacts("btk_preview_ws", policy="session")
if not EnvUtils.workspace_root():
    EnvUtils.set_current_workspace(_workspace_store.dir_path())


def _drawable():
    """A session that can draw the overlay, for ``attach`` in one that cannot."""
    return mock.patch.multiple(
        ShadowPreview,
        refusal=classmethod(lambda cls: ""),
        _enable=classmethod(lambda cls: True),
    )


class TestShaderText(unittest.TestCase):
    """The assembled fragment: Blender's hook around the shared body."""

    def test_the_hook_precedes_the_shared_body_and_main_follows(self):
        text = ShadowPreview.fragment_source()
        body = ptk.ShadowHorizon.shader_source("glsl")
        self.assertIn(body, text)
        self.assertLess(text.index("SH_Fetch(int tile"), text.index("float ShAlpha("))
        self.assertLess(text.index("float ShAlpha("), text.index("fragColor = "))
        self.assertIn("texelFetch(horizonMap", text)

    def test_the_uniform_block_matches_what_the_draw_fills(self):
        """``_plane_params`` packs eight vec4s in the struct's order; a member
        added on one side without the other reads as garbage, silently."""
        struct = ShadowPreview.params_struct()
        for member in (
            "origin",
            "axisA",
            "axisB",
            "axisUp",
            "source",
            "sourceSize",
            "bounds",
            "rect",
        ):
            self.assertIn(f"vec4 {member};", struct)
        self.assertEqual(struct.count("vec4 "), 8)


class TestFrameMath(unittest.TestCase):
    """``frame_params``: the contact's LOCAL frame into world space."""

    def test_identity_contact_is_the_bakes_frame(self):
        import numpy as np

        m = np.eye(4)
        origin, a, b, up, ground = ShadowPreview.frame_params(
            m, 0.0, ShadowPreview.LOCAL_A, ShadowPreview.LOCAL_B, ShadowPreview.LOCAL_UP
        )
        self.assertEqual(origin, [0.0, 0.0, 0.0])
        self.assertEqual(a, [1.0, 0.0, 0.0])
        self.assertEqual(b, [0.0, 1.0, 0.0])
        self.assertEqual(up, [0.0, 0.0, 1.0])
        self.assertEqual(ground, 0.0)

    def test_the_frame_is_local_not_the_records_exporter_axes(self):
        """The record's ``HORIZON_FRAME`` is ``(X, -Z)`` in the file's axes;
        the bake ran with ``up = 2`` in the contact's own frame, so the
        preview's B is local +Y and its up is local +Z."""
        self.assertEqual(ShadowPreview.LOCAL_B, (0.0, 1.0, 0.0))
        self.assertEqual(ShadowPreview.LOCAL_UP, (0.0, 0.0, 1.0))
        self.assertEqual(ShadowRig.HORIZON_FRAME[1], (0.0, 0.0, -1.0))

    def test_a_rotated_lifted_contact(self):
        """Yaw 90 degrees about Z: local X becomes world Y. The contact sits
        0.5 above a ground at 0, so the ground is -0.5 along the frame's up
        -- the height the shared body projects every fragment to."""
        import numpy as np

        c, s = math.cos(math.pi / 2), math.sin(math.pi / 2)
        m = np.array(
            [[c, -s, 0, 1.0], [s, c, 0, 2.0], [0, 0, 1, 0.5], [0, 0, 0, 1]], float
        )
        origin, a, b, up, ground = ShadowPreview.frame_params(
            m, 0.0, ShadowPreview.LOCAL_A, ShadowPreview.LOCAL_B, ShadowPreview.LOCAL_UP
        )
        self.assertEqual(origin, [1.0, 2.0, 0.5])
        for got, want in zip(a, (0.0, 1.0, 0.0)):
            self.assertAlmostEqual(got, want, places=9)
        for got, want in zip(b, (-1.0, 0.0, 0.0)):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual(up, [0.0, 0.0, 1.0])
        self.assertAlmostEqual(ground, -0.5)

    def test_up_is_never_a_cross_product_of_the_bearing_axes(self):
        """``cross(B, A)`` is -Z for this frame (X toward Y is a positive
        turn about Z); the up the map was baked with is +Z. Deriving up from
        the bearing sense put every Blender source below the horizon."""
        import numpy as np

        a, b = np.array(ShadowPreview.LOCAL_A), np.array(ShadowPreview.LOCAL_B)
        self.assertEqual(np.cross(b, a).tolist(), [0.0, 0.0, -1.0])
        self.assertEqual(list(ShadowPreview.LOCAL_UP), [0.0, 0.0, 1.0])


class TestLifecycleHeadless(unittest.TestCase):
    """The plane-side contract, without a draw loop."""

    def setUp(self):
        import bpy

        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 1))
        self.cube = bpy.context.active_object
        self.rig = ShadowRig.create(
            [self.cube],
            light_pos=(5, 5, 10),
            texture_res=64,
            rig_type="horizon",
            horizon_size=32,
            horizon_spans=2,
        )
        self.plane = self.rig.shadow_plane
        self.rig_plane_name = self.plane.name
        self._paths = [self.rig.texture_path, self.rig.horizon_path]

    def tearDown(self):
        ScriptJobManager.instance().unsubscribe_all(ShadowPreview._OWNER)
        ShadowPreview._planes.clear()
        ShadowPreview._held, ShadowPreview._held_for_save = [], []
        for path in self._paths:
            try:
                if path and os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    def test_headless_is_refused_with_the_reason(self):
        self.assertIn("background", ShadowPreview.refusal())
        with self.assertRaises(ValueError) as caught:
            ShadowPreview.attach(self.plane)
        self.assertIn("background", str(caught.exception))
        self.assertFalse(ShadowPreview.is_attached(self.plane))
        self.assertFalse(self.plane.hide_get(), "a refused attach borrows nothing")

    def test_a_map_no_datablock_holds_is_read_from_its_file(self):
        """Nothing uses the map's datablock, so a file saved and opened again
        holds none, and the preview called the map missing. Fixed: 2026-12-24"""
        import bpy

        def drawn_as(image):
            return image.colorspace_settings.name, image.alpha_mode, tuple(image.size)

        path = ShadowRig._plane_horizon_path(self.plane)
        written = ShadowPreview._horizon_image(self.plane)
        before = drawn_as(written)
        bpy.data.images.remove(written)
        with self.assertRaises(ValueError) as caught:
            ShadowPreview.attach(self.plane)
        self.assertIn("background", str(caught.exception), "the map was found")
        read = ShadowPreview._horizon_image(self.plane)
        self.assertEqual(drawn_as(read), before, "data, not color")
        bpy.data.images.remove(read)
        os.remove(path)
        with self.assertRaises(ValueError) as caught:
            ShadowPreview.attach(self.plane)
        self.assertIn("missing", str(caught.exception))

    def test_a_projected_plane_is_refused_first(self):
        projected = ShadowRig.create(
            [self.cube], light_pos=(5, 5, 10), texture_res=64, source_name="other"
        )
        self._paths.append(projected.texture_path)
        with self.assertRaises(ValueError) as caught:
            ShadowPreview.attach(projected.shadow_plane)
        self.assertIn("not a horizon", str(caught.exception))

    def test_plane_params_read_the_rig_without_drawing(self):
        """Everything the draw needs, from the stamps and the live matrices."""
        params, image = ShadowPreview._plane_params(self.plane)
        self.assertIsNotNone(image)
        self.assertEqual(image.name, f"{self.rig._name_base}_horizon")
        self.assertEqual(len(params), 32, "eight vec4s")
        record = ShadowRig.plane_record(self.plane)
        hz = record["horizon"]
        self.assertEqual(params[7], float(hz["size"]))
        self.assertEqual(params[11], float(hz["spans"]))
        # The pyramid's levels follow from the size (log2), as every reader
        # derives them: the record states the layout alone (2026-10-20).
        self.assertEqual(params[15], float(round(math.log2(hz["size"]))))
        self.assertEqual(params[19], 1.0, "a positional source: w = 1")
        self.assertEqual(params[22], float(hz["height_scale"]))
        self.assertEqual(params[24:28], [float(v) for v in hz["bounds"]])
        contact = ShadowRig._plane_contact(self.plane)
        for got, want in zip(params[0:3], contact.matrix_world.translation):
            self.assertAlmostEqual(got, want, places=6)

    def test_the_record_is_the_same_with_the_plane_borrowed(self):
        """The plane hidden behind its preview, and handed back."""
        before = ShadowRig.plane_record(self.plane)
        self._simulate_attach()
        self.assertTrue(self.plane.hide_get())
        self.assertEqual(ShadowRig.plane_record(self.plane), before)
        self.assertEqual(
            [o.name for o in ShadowPreview.attached_planes()], [self.plane.name]
        )
        self.assertTrue(ShadowPreview.detach(self.plane))
        self.assertFalse(self.plane.hide_get(), "visibility handed back")
        self.assertNotIn(ShadowPreview.HIDDEN_PROP, self.plane)
        self.assertEqual(ShadowRig.plane_record(self.plane), before)
        self.assertFalse(ShadowPreview.detach(self.plane), "nothing left to detach")

    def test_the_export_bracket_stands_the_preview_down_and_republishes(self):
        """The ``"shadow_preview"`` stager hands the visibility back before any
        producer runs, and the ``SHADOWS`` producer then records the planes --
        inside one export bracket, which puts the preview back once the write
        is done, however often it staged."""
        import json

        from blendertk.node_utils.data_nodes import DataNodes

        self._simulate_attach()
        FbxUtils.stage(())
        with FbxUtils.export_prepared(
            FbxUtils.export_context(), only=[ptk.SceneRecords.SHADOWS]
        ) as snapshot:
            self.assertFalse(self.plane.hide_get(), "visible again before the export")
            self.assertEqual(ShadowPreview.attached_planes(), [])
            self.assertIn(ptk.SceneRecords.SHADOWS.key, snapshot.records)
            node = DataNodes.get_export_node(create=False)
            self.assertIsNotNone(node)
            payload = json.loads(node[ptk.SceneRecords.SHADOWS.key])
        self._assert_behind_its_preview()
        (record,) = [p for p in payload["planes"] if p["name"] == self.plane.name]
        self.assertTrue(record["silhouette"]["texture"])
        self.assertFalse(record["silhouette"]["draw"], "a horizon rig's fallback")

    def test_a_cancel_never_leaves_a_plane_out_of_its_preview(self):
        """Ctrl+C while the planes were shown for a write or a save, or hidden
        again, left the one at hand and those after it out of their previews.
        Mirror of mayatk's. Added: 2026-12-24"""
        other = ShadowRig.create(
            [self.cube],
            light_pos=(5, 5, 10),
            texture_res=64,
            rig_type="horizon",
            horizon_size=32,
            horizon_spans=2,
            source_name="other",
        )
        self._paths += [other.texture_path, other.horizon_path]
        first, second = self.plane, other.shadow_plane
        for self.plane in (second, first):
            self._simulate_attach()

        def look():
            return {
                p.name: (p.hide_get(), ShadowPreview.is_attached(p)) for p in (first, second)
            }

        def stopping(name, nth):
            real, calls = getattr(ShadowPreview, name).__func__, []

            def run(cls, plane):
                calls.append(plane)
                if len(calls) == nth:
                    raise KeyboardInterrupt
                return real(cls, plane)

            return mock.patch.object(ShadowPreview, name, classmethod(run))

        def export():
            with FbxUtils.export_prepared(FbxUtils.export_context()):
                pass

        def save():
            try:
                ShadowPreview._before_save()
            finally:  # Blender runs the next handler whatever became of this one
                try:
                    ShadowPreview._after_save()
                except KeyboardInterrupt:
                    ShadowPreview._after_save()
                    raise

        before = look()
        self.assertEqual(before, dict.fromkeys(before, (True, True)))
        for write in (export, save):
            for name in ("_give_back", "_borrow"):
                for nth in (1, 2):
                    with self.subTest(write=write.__name__, cancel=name, plane=nth):
                        with stopping(name, nth), self.assertRaises(KeyboardInterrupt):
                            write()
                        self.assertEqual(look(), before)
                        self.assertEqual(ShadowPreview._held, [])
                        self.assertEqual(ShadowPreview._held_for_save, [])

    def test_merging_another_files_records_puts_the_preview_back(self):
        """A library made local has its deliverables produced again from the
        merged file (``SceneStoreBase._settle_carriers``): a publish with no write
        after it, which stood the preview down and left it down until the
        next export. Added: 2026-12-24"""
        import bpy

        from blendertk.node_utils.data_nodes import DataNodes, _Carrier

        self._simulate_attach()
        foreign = bpy.data.objects.new("data_export.001", None)
        bpy.context.scene.collection.objects.link(foreign)
        foreign[ptk.SceneRecords.LIGHTMAPS.key] = '{"version": 1}'
        carrier = _Carrier(DataNodes._object_values(foreign), [foreign])
        DataNodes.merge_carriers({ptk.Scope.DELIVERABLE: carrier}, source="MOD")
        self._assert_behind_its_preview()

    def test_an_export_ships_a_previewed_plane(self):
        """A preview hides its plane, and the Scene Exporter stood it down in
        its publishing task, after it had read the scene: the Visible scope
        left the plane out, a USD without that task dropped it before the
        write, and Check Hidden Geometry refused the run over it. Added:
        2026-12-24"""
        self._simulate_attach()
        for name, run in self._runs().items():
            with self.subTest(run=name):
                self.assertIn(self.plane.name, self._shipped(run()))
                self._assert_behind_its_preview()

    def _runs(self):
        """The Scene Exporter's runs and a hand-off's that read what is visible,
        each a callable that writes a file and returns its path."""
        import shutil
        import tempfile

        import bpy

        from blendertk.env_utils.handoff_export import BlenderExportMixin
        from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter

        folder = tempfile.mkdtemp(prefix="previewed_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        names = [self.cube.name, self.plane.name]

        def handed():
            return [bpy.data.objects[name] for name in names]

        def exported(name, objects, **tasks):
            exporter = SceneExporter(log_level="ERROR")
            self.assertTrue(
                exporter.perform_export(
                    export_dir=folder,
                    objects=objects or handed(),
                    output_name=name,
                    tasks=tasks,
                )
            )
            return exporter.export_path

        class Bridge(BlenderExportMixin, ptk.HandoffBridge):
            carriers = ("fbx", "usd")

        def sent():
            path = os.path.join(folder, "sent.fbx")
            Bridge()._export_payload(handed(), path, {})
            return path

        visible = SceneExporter.objects_to_export
        return {
            "visible_fbx": lambda: exported("visible", visible),
            "visible_usd": lambda: exported("visible", visible, output_format="usd"),
            "handed_usd": lambda: exported("handed", None, output_format="usd"),
            "checked_fbx": lambda: exported("checked", None, check_hidden_geometry=True),
            "sent_fbx": sent,
        }

    def _save(self, name="previewed.blend", **options):
        import bpy

        path = os.path.join(_workspace_store.dir_path(), name)
        self._paths.append(path)
        bpy.ops.wm.save_as_mainfile(filepath=path, **options)
        return path

    def _saved_hidden(self):
        """A file that holds the plane hidden behind a preview: what a save made
        before 2026-12-24, and an autosave or a crash file, which run no save
        handler."""
        self._simulate_attach()
        ScriptJobManager.instance().unsubscribe_all(ShadowPreview._OWNER)
        return self._save("hidden.blend")

    def _open(self, path):
        """*path* opened as a session that drew no preview has it."""
        import bpy

        ShadowPreview._planes.clear()
        names = self.cube.name, self.plane.name
        bpy.ops.wm.open_mainfile(filepath=path)
        self.cube, self.plane = (bpy.data.objects[name] for name in names)

    def test_a_saved_file_holds_no_preview(self):
        """A preview hides its plane, and the file kept it hidden: opened again,
        the plane was gone from the view with no preview in its place, for every
        Blender without blendertk too. The open file keeps its preview, after a
        save, a copy and a save that failed. Added: 2026-12-24"""
        import bpy

        self._simulate_attach()
        path = self._save()
        self._assert_behind_its_preview()
        copy = self._save("copied.blend", copy=True)
        self._assert_behind_its_preview()
        with self.assertRaises(RuntimeError):
            bpy.ops.wm.save_as_mainfile(filepath=os.path.join(path, "no", "x.blend"))
        self._assert_behind_its_preview()
        for saved in (path, copy):
            with self.subTest(os.path.basename(saved)):
                self._open(saved)
                self.assertFalse(self.plane.hide_get(), "hidden in the saved file")
                self.assertNotIn(ShadowPreview.HIDDEN_PROP, self.plane)

    def test_a_plane_the_person_hid_stays_hidden_through_a_save(self):
        self.plane.hide_set(True)
        self._simulate_attach()
        self._open(self._save())
        self.assertTrue(self.plane.hide_get())
        self.assertNotIn(ShadowPreview.HIDDEN_PROP, self.plane)

    def test_a_save_inside_an_export_leaves_the_plane_to_the_export(self):
        self._simulate_attach()
        with FbxUtils.export_prepared(FbxUtils.export_context()):
            self._save()
            self.assertFalse(self.plane.hide_get(), "hidden from the write")
        self._assert_behind_its_preview()

    def test_a_file_saved_hidden_ships_its_plane(self):
        """Only turning a preview on registered its stager, and what stood down
        was what this session had drawn: a file saved with one on and opened in
        another session shipped no plane, from the Scene Exporter or a hand-off,
        even named to them. Added: 2026-12-24"""
        path = self._saved_hidden()
        for name, run in self._runs().items():
            with self.subTest(run=name):
                self._open(path)
                self.assertTrue(self.plane.hide_get())
                self.assertIn(self.plane.name, self._shipped(run()))

    def test_a_file_opened_hidden_shows_its_plane(self):
        """The UI handler's install: the plane is back in the view, in a file
        opened after it and in the one open as it runs. Added: 2026-12-24"""
        from blendertk.ui_utils.blender_ui_handler import BlenderUiHandler

        path = self._saved_hidden()
        self._open(path)
        self.assertTrue(self.plane.hide_get())
        self.assertTrue(BlenderUiHandler._install_shadow_preview())
        self.assertFalse(self.plane.hide_get(), "the file open at startup")
        self.assertNotIn(ShadowPreview.HIDDEN_PROP, self.plane)
        self._open(path)
        self.assertFalse(self.plane.hide_get(), "a file opened later")
        self.assertEqual(ShadowPreview.attached_planes(), [])

    def test_installing_again_keeps_a_standing_preview(self):
        self._simulate_attach()
        ShadowPreview.install()
        self._assert_behind_its_preview()

    def test_a_preview_turned_on_and_off_in_a_reopened_file_shows_the_plane(self):
        """It took the plane for one the person had hidden, and left it so, with
        nothing on it that said why. Added: 2026-12-24"""
        self._open(self._saved_hidden())
        self._simulate_attach()
        self.assertTrue(ShadowPreview.detach(self.plane))
        self.assertFalse(self.plane.hide_get())

    def test_another_files_plane_of_the_same_name_wears_no_preview(self):
        """What the session draws was a name, so a file opened next had its own
        ``Box_shadow`` drawn twice. Added: 2026-12-24"""
        path = self._save()
        self._simulate_attach()
        import bpy

        bpy.ops.wm.open_mainfile(filepath=path)
        self.plane = bpy.data.objects[self.rig_plane_name]
        self.assertFalse(ShadowPreview.is_attached(self.plane))
        self.assertEqual(ShadowPreview._planes, [])

    def _assert_behind_its_preview(self):
        self.assertTrue(self.plane.hide_get())
        self.assertTrue(ShadowPreview.is_attached(self.plane))
        self.assertEqual(ShadowPreview._planes, [self.plane.name])
        self.assertEqual(ShadowPreview._held, [])

    def test_a_visible_only_send_takes_a_previewed_plane(self):
        """Bug: a bridge's Visible Only scope read the scene with the preview
        standing, which hides its plane, so the send left the plane out. One the
        person hid stays out. Added: 2026-12-24"""
        from blendertk.env_utils.handoff_export import BlenderExportMixin

        self._simulate_attach()
        self.assertIn(self.plane, BlenderExportMixin._visible_objects())
        self._assert_behind_its_preview()
        ShadowPreview.detach(self.plane)
        self.plane.hide_set(True)
        self.assertNotIn(self.plane, BlenderExportMixin._visible_objects())

    @staticmethod
    def _shipped(path):
        """The name of every node the written *path* holds."""
        if path.endswith(".fbx"):
            return ptk.FbxFile.load(path, raw_payloads=False).object_names("Model")
        from pxr import Usd

        stage = Usd.Stage.Open(path)
        return [prim.GetName() for prim in stage.Traverse()]

    def _simulate_attach(self):
        """``attach``, where the overlay can start."""
        with _drawable():
            ShadowPreview.attach(self.plane)

    def test_deleting_a_previewed_rig_stands_the_preview_down_first(self):
        """A delete stands a standing preview down before the plane goes, so
        nothing stays registered for an object that no longer exists."""
        import bpy

        self._simulate_attach()
        name = self.plane.name
        ShadowRig.delete_rigs([self.plane])
        self.assertIsNone(bpy.data.objects.get(name))
        self.assertEqual(ShadowPreview.attached_planes(), [])
        self.assertEqual(ShadowPreview._planes, [])

    def test_a_recalculate_rebinds_a_standing_preview_or_only_warns(self):
        """Recalculate re-bakes the map; a standing preview is re-attached.
        Headless the re-attach is refused (no draw loop) and that is a
        WARNING: the recalculate itself succeeds."""
        self._simulate_attach()
        refreshed = ShadowRig.refresh_silhouette([self.plane])
        self.assertEqual([p.name for p in refreshed], [self.plane.name])
        self.assertTrue(os.path.exists(self.rig.horizon_path))
        self._assert_behind_its_preview()

    def test_a_rebuild_carries_the_preview_state_and_only_warns_headless(self):
        """Rebuild deletes and re-creates the plane: the preview follows the
        rig where a session can draw, is refused with a warning here, and
        never blocks the rebuild."""
        self._simulate_attach()
        rebuilt = ShadowRig.rebuild(self.plane)
        self.assertIsNotNone(rebuilt)
        self._paths.extend([rebuilt.texture_path, rebuilt.horizon_path])
        self.assertEqual(rebuilt.rig_type, "horizon")
        self.assertEqual(ShadowPreview.attached_planes(), [])
        self.assertFalse(rebuilt.shadow_plane.hide_get())

    def test_toggle_reports_per_plane_and_never_stops_at_a_failure(self):
        done, failed = ShadowPreview.toggle([self.plane, "no_such_plane"], on=False)
        self.assertEqual(done, [self.plane])
        self.assertEqual(len(failed), 1)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    sys.exit(not report_suite(__name__))
