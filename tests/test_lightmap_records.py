# !/usr/bin/python
# coding=utf-8
"""The lightmap records of a file that links another's baked objects, in Blender.

A linked object may share its name with one of the file's own, so what the records
answer of either is read off the object, never off the name. The rules both hosts
share are held by pythontk's ``tests/test_lightmap_records_base.py``. Added: 2026-12-27
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for _path in (REPO, os.path.join(MONO, "pythontk")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402

from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker  # noqa: E402
from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords  # noqa: E402
from blendertk.mat_utils.bake_sets import LightmapExcludeSet, LightmapIsolateSet  # noqa: E402


class TestABakeWaitingForTheSave(unittest.TestCase):
    """A map baked again in place waits in the session until the file is saved.

    Bug: a save into another project spelled its folder from that project before the
    save's commit looked for it from the old one: a map no object read, it was deleted.
    Fixed: 2026-12-29
    """

    def test_a_save_into_another_project_takes_it_along(self):
        for copy in (False, True):
            with self.subTest(copy=copy):
                bpy.ops.wm.read_factory_settings(use_empty=True)
                store = ptk.TempArtifacts.scoped("btk_lightmap_waiting")
                self.addCleanup(store.cleanup)
                root = store.dir_path()
                for project in ("here", "far/away/there"):
                    os.makedirs(os.path.join(root, project, "scenes"))
                    open(os.path.join(root, project, "workspace.mel"), "w").close()
                bpy.ops.wm.save_as_mainfile(filepath=os.path.join(root, "here", "scenes", "shot.blend"))
                bpy.ops.mesh.primitive_cube_add(size=1)
                cube = bpy.context.active_object
                home = os.path.join(root, "here", "maps", "Wall.exr")
                os.makedirs(os.path.dirname(home))
                for text in ("first", "again"):
                    path = LightmapRecords._stage(home) if text == "again" else home
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    LightmapRecords.commit({cube.name: path})
                    if text == "first":
                        bpy.ops.wm.save_mainfile()
                there = os.path.join(root, "far", "away", "there", "scenes", "shot.blend")
                bpy.ops.wm.save_as_mainfile(filepath=there, copy=copy)
                for reopened in (False, True):
                    if reopened:
                        bpy.ops.wm.open_mainfile(filepath=there)
                        cube = bpy.data.objects[0]
                    with open(LightmapRecords.lightmap_info(cube)["path"], encoding="utf-8") as fh:
                        self.assertEqual(fh.read(), "again")
        bpy.ops.wm.read_factory_settings(use_empty=True)


class TestALinkedTwin(unittest.TestCase):
    """This file's "Wall" beside a linked "Wall", each with a map of its own."""

    def setUp(self):
        store = ptk.TempArtifacts.scoped("btk_lightmap_records")
        self.addCleanup(store.cleanup)
        self.addCleanup(self._new)
        self.root = store.dir_path()
        room = self._baked("room", "Wall")
        self._baked("house", "Wall")
        with bpy.data.libraries.load(room, link=True) as (_held, wanted):
            wanted.objects = ["Wall"]
        (self.linked,) = wanted.objects
        bpy.context.scene.collection.objects.link(self.linked)
        bpy.context.view_layer.update()
        (self.own,) = [o for o in bpy.data.objects if o.name == "Wall" and o.library is None]

    @staticmethod
    def _new():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def _baked(self, scene, name):
        """A saved file of its own folder: one cube, its map ``<scene>.exr`` recorded."""
        self._new()
        path = os.path.join(self.root, scene, f"{scene}.blend")
        os.makedirs(os.path.join(self.root, scene, "maps"))
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.mesh.primitive_cube_add(size=1)
        cube = bpy.context.active_object
        cube.name = cube.data.name = name
        cube.data.uv_layers.new(name="lightmap")
        texture = os.path.join(self.root, scene, "maps", f"{scene}.exr")
        with open(texture, "wb") as fh:
            fh.write(b"x")
        LightmapRecords.commit({name: texture})
        bpy.ops.wm.save_mainfile()
        return path

    def test_each_is_told_its_own_map(self):
        for node, scene in ((self.linked, "room"), (self.own, "house")):
            with self.subTest(scene):
                path = LightmapRecords.lightmap_info(node)["path"]
                self.assertEqual(os.path.basename(path), f"{scene}.exr")

    def test_a_set_that_holds_the_linked_one_leaves_the_own_one_to_bake(self):
        for held, expected in ((self.linked, ["Wall"]), (self.own, [])):
            with self.subTest(linked=held is self.linked):
                LightmapExcludeSet.define([held])
                self.assertEqual(LightmapBaker.bake_targets([self.own]), expected)
        LightmapExcludeSet.define([])
        for held, role in ((self.linked, "baked"), (self.own, "isolated")):
            with self.subTest(role=role):
                LightmapIsolateSet.define([held])
                self.assertEqual(LightmapRecords.scene_state()["Wall"]["role"], role)

    def test_a_map_only_the_linked_one_reads_is_its_own_files(self):
        """A bake here gives it no new owner, and a Move leaves its file."""
        claims = LightmapRecords.claims()
        self.assertIn(LightmapRecords.FOREIGN, claims["room.exr"])
        self.assertNotIn(LightmapRecords.FOREIGN, claims["house.exr"])
        LightmapRecords.relocate_lightmaps(os.path.join(self.root, "moved"), mode="move")
        for scene, left in (("room", True), ("house", False)):
            with self.subTest(scene):
                texture = os.path.join(self.root, scene, "maps", f"{scene}.exr")
                self.assertEqual(os.path.isfile(texture), left)
                self.assertTrue(os.path.isfile(os.path.join(self.root, "moved", f"{scene}.exr")))


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    report_suite(__name__)
