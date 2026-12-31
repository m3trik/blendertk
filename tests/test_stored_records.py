# !/usr/bin/python
# coding=utf-8
"""What a scene's stored records are to a write, in Blender.

A delivery opened again holds the records of its bakes and rigs and none of the
marks they are made from. A write states them (``ptk.ExportSnapshot.compose``):
what each tool says now, then what stands of every data node's, the scene's own
first, joined by node. It never edits one. Mirror of mayatk's
``tests/test_stored_records.py``. Added: 2026-12-26
"""

import contextlib
import json
import logging
import os
import shutil
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for _path in (REPO, os.path.join(MONO, "pythontk")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402

from blendertk.edit_utils.lods import LodUtils  # noqa: E402
from blendertk.env_utils._env_utils import EnvUtils  # noqa: E402
from blendertk.env_utils.fbx_utils import FbxUtils  # noqa: E402
from blendertk.env_utils.handoff_export import BlenderExportMixin  # noqa: E402
from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter  # noqa: E402
from blendertk.env_utils.scene_import import SceneImport  # noqa: E402
from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords  # noqa: E402
from blendertk.env_utils.web_export import LightmapWebExport  # noqa: E402
from blendertk.mat_utils.render_opacity.render_effects import RenderEffects  # noqa: E402
from blendertk.node_utils.data_nodes import DataNodes  # noqa: E402
from blendertk.rig_utils.shadow_rig import ShadowRig  # noqa: E402

SR = ptk.SceneRecords


class _Bridge(BlenderExportMixin, ptk.HandoffBridge):
    include_data_export = True


class _Case(unittest.TestCase):
    def setUp(self):
        store = ptk.TempArtifacts.scoped("btk_stored_records")
        self.addCleanup(store.cleanup)
        self.addCleanup(self._new)
        self.root, self._files = store.dir_path(), 0
        self._new()

    # ---- the scene
    @staticmethod
    def _new():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        FbxUtils._export_depth = 0

    @staticmethod
    def _lit(name, texture="", parent=None, x=0.0):
        """A cube with the mark a bake of *texture* leaves."""
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x, 0, 0))
        cube = bpy.context.active_object
        cube.name = cube.data.name = name
        cube.parent = parent
        if texture:
            cube.data.uv_layers.new(name="lightmap")
            cube["lightmapInfo"] = json.dumps(
                {"map": texture, "scaleOffset": [1, 1, 0, 0], "uv_set": "lightmap", "uv": 1}
            )
        bpy.context.view_layer.update()
        return cube

    def _reopened(self, *cubes):
        """Publish the marks of *cubes* and take them off: what a delivery opened
        again holds, in place."""
        LightmapRecords.refresh_export_metadata()
        for cube in cubes:
            del cube["lightmapInfo"]

    def _save(self, name):
        path = os.path.join(self.root, name)
        bpy.ops.wm.save_as_mainfile(filepath=path)
        return path

    def _module(self, name, *objects):
        """A saved scene of *objects*, ``(name, texture)``, holding their records."""
        self._reopened(*[self._lit(leaf, texture) for leaf, texture in objects])
        path = self._save(name)
        self._new()
        return path

    def _delivery(self, *objects):
        """A delivered FBX of *objects*."""
        for name, texture in objects:
            self._lit(name, texture)
        LightmapRecords.refresh_export_metadata()
        path = self._exporter()
        self._new()
        return path

    @staticmethod
    def _brought(path, link):
        """The objects of the scene file at *path*, linked or appended."""
        with bpy.data.libraries.load(path, link=link) as (held, wanted):
            wanted.objects = [name for name in held.objects if not name.startswith("data_internal")]
        for node in wanted.objects:
            bpy.context.scene.collection.objects.link(node)
        bpy.context.view_layer.update()
        return wanted.objects

    @staticmethod
    def _stores():
        """Every text on every data node of the file, a library's too."""
        holders = [o for o in bpy.data.objects if o.name.startswith(("data_export", "data_internal"))]
        return {
            f"{holder.library and holder.library.name}:{holder.name}.{name}": value
            for holder in (*holders, *bpy.data.scenes)
            for name, value in holder.items()
            if isinstance(value, str) and value
        }

    # ---- the routes
    def _path(self, extension="fbx"):
        self._files += 1
        return os.path.join(self.root, f"file{self._files}.{extension}")

    @staticmethod
    def _tops():
        return [o for o in bpy.context.scene.objects if not o.name.startswith("data_")]

    def _handoff(self, objects=None):
        path = self._path()
        _Bridge()._export_payload(objects or self._tops(), path, {"INCLUDE_ANIMATION": False})
        return path

    def _exporter(self, objects=None, **tasks):
        self._files += 1
        name, objects = f"file{self._files}", objects or self._tops()
        SceneExporter(log_level="ERROR").perform_export(
            export_dir=self.root,
            objects=lambda: list(objects),
            output_name=name,
            tasks={"export_data_node": True, "output_format": "fbx", **tasks},
        )
        return os.path.join(self.root, f"{name}.fbx")

    def _glb(self, objects=None):
        path = self._path("glb")
        LightmapWebExport().export_glb(path, objects=objects)
        return path

    def _export_scene(self, _objects=None):
        path = self._path()
        EnvUtils.export_scene(path, "fbx")
        return path

    def _routes(self):
        return {
            "hand-off": self._handoff,
            "Scene Exporter": self._exporter,
            "Export for Web": self._glb,
            "Export Scene": self._export_scene,
        }

    def _stated(self, path, spec=SR.LIGHTMAPS):
        """The payload the one data node of the file states of *spec*, held to be on
        one alone; without the ids, which are new in every file."""
        if path.endswith(".glb"):
            return spec.without_ids(SR.glb_held(self._document(path), [spec.key]).get(spec.key))
        rows = ptk.FbxFile.load(path).user_properties(spec.key, named=True)
        self.assertLessEqual(len(rows), 1, "one record on one data node")
        return spec.without_ids(spec.decode(rows[0][1])) if rows else None

    @staticmethod
    def _document(path):
        """The JSON of the GLB at *path*."""
        with open(path, "rb") as file:
            data = file.read()
        return json.loads(data[20 : 20 + int.from_bytes(data[12:16], "little")])

    def _maps(self, path):
        """``{object: map}`` of the lightmaps the file states, each held to be of one of
        its nodes."""
        payload = self._stated(path) or {}
        maps = {o["name"]: o["map"] for o in payload.get("objects", [])}
        if path.endswith(".glb"):
            nodes = [node.get("name") for node in self._document(path)["nodes"]]
        else:
            nodes = ptk.FbxFile.load(path).object_names("Model")
        self.assertEqual([list(nodes).count(name) for name in maps], [1] * len(maps), (maps, nodes))
        return maps

    def _written(self, *names):
        """``(route, file)`` of each route writing the objects *names*, and the scene held
        the same after each."""
        files = []
        for name, route in self._routes().items():
            if names and name == "Export Scene":
                continue  # its selection never holds the hidden data node: no record
            before = self._stores()
            files.append((name, route([bpy.data.objects[each] for each in names] or None)))
            self.assertEqual(self._stores(), before, (name, "a write edits no record"))
        return files



class TestAModuleBroughtIn(_Case):
    """Its data node stands beside the scene's own, or is merged into it: every file
    states both. The first export deleted the module's, or the merge dropped it."""

    OWN, MODULE = ("Mine", "mine.exr"), ("Crate", "crate.exr")

    def _own(self):
        self._lit(*self.OWN, x=5.0)
        LightmapRecords.refresh_export_metadata()

    def _ships_both(self):
        for _ in range(2):
            for route, path in self._written():
                with self.subTest(route=route):
                    self.assertEqual(self._maps(path), dict([self.OWN, self.MODULE]))

    def test_a_delivery_by_the_stock_import(self):
        path = self._delivery(self.MODULE)
        self._own()
        bpy.ops.import_scene.fbx(filepath=path)
        self._ships_both()

    def test_a_web_file_by_the_stock_import(self):
        self._lit(*self.MODULE)
        LightmapRecords.refresh_export_metadata()
        path = self._glb()
        self._new()
        self._own()
        bpy.ops.import_scene.gltf(filepath=path)
        self._ships_both()

    def test_two_deliveries_and_no_record_of_its_own(self):
        first, second = self._delivery(self.OWN), self._delivery(self.MODULE)
        for path in (first, second):
            bpy.ops.import_scene.fbx(filepath=path)
        self._ships_both()

    def test_one_delivery_twice_is_two(self):
        """Each import of ours has a stamp of its own, on its objects and in its lists."""
        path = self._delivery(self.MODULE)
        for _ in range(2):
            FbxUtils.import_fbx(path)
        lists = [json.loads(c.values[SR.LIGHTMAPS.key])["objects"] for c in DataNodes.carriers() if c.values]
        ids = [entry["name_id"] for entries in lists for entry in entries]
        self.assertEqual(len({id.partition(".")[0] for id in ids}), 2, ids)
        self.assertEqual([len(DataNodes.nodes_carrying()[id]) for id in ids], [1, 1])
        for route, path in self._written():
            with self.subTest(route=route):
                self.assertEqual(self._maps(path), dict.fromkeys(("Crate", "Crate.001"), "crate.exr"))

    def test_a_scene_file_linked_or_appended(self):
        path = self._module("module.blend", self.MODULE)
        for link in (True, False):
            with self.subTest(link=link):
                self._new()
                self._own()
                self._brought(path, link)
                self._ships_both()

    def test_an_object_renamed_right_after_the_import(self):
        """Nothing of ours ran in between: the import itself says which object is meant.
        Ours says so with no handler of ours in the session yet, a person's by them."""
        delivery, module = self._delivery(self.MODULE), self._module("module.blend", self.MODULE)
        self._lit(*self.MODULE)
        LightmapRecords.refresh_export_metadata()
        web, folder = self._glb(), os.path.join(module, "Object")

        def appended():
            for name in ("Crate", "data_export"):
                bpy.ops.wm.append(filepath=os.path.join(folder, name), directory=folder, filename=name)

        ours = {
            "import_fbx": lambda: FbxUtils.import_fbx(delivery),
            "import_scene, a GLB": lambda: SceneImport().import_scene(web),
            "import_scene_file": lambda: EnvUtils.import_scene_file(module),
            "link_blend_file": lambda: EnvUtils.link_blend_file(module, link=False, instance=False),
        }
        persons = {
            "File > Import > FBX": lambda: bpy.ops.wm.fbx_import(filepath=delivery),
            "File > Import > glTF": lambda: bpy.ops.import_scene.gltf(filepath=web),
            "File > Append": appended,
            "libraries.load": lambda: self._brought(module, link=False),
        }
        for route, bring in {**ours, **persons}.items():
            self._new()
            DataNodes.remove_path_rebase() if route in ours else DataNodes.install_path_rebase()
            bring()
            bpy.data.objects["Crate"].name = "Barrel"
            with self.subTest(route=route):
                self.assertEqual(self._maps(self._exporter()), {"Barrel": "crate.exr"})

    def test_a_delivery_of_the_release_before(self):
        """The viewer and the engine refuse its records, a scene never does: they are its
        from the import on. Bug (2026-12-29): the next file held none, and a bake of
        another object wrote over them."""
        delivery = self._delivery(self.MODULE)
        self._lit(*self.MODULE)
        LightmapRecords.refresh_export_metadata()
        web = self._glb()
        for path, quote in ((delivery, '"'), (web, '\\"')):
            with open(path, "r+b") as file:
                start = f"{quote}version{quote}: %d, {quote}objects{quote}"
                now, old = ((start % v).encode() for v in (SR.LIGHTMAPS.version, 4))
                data = file.read()
                self.assertIn(now, data)
                file.seek(0)
                file.write(data.replace(now, old))
        for route, bring in {
            "import_fbx": lambda: FbxUtils.import_fbx(delivery),
            "import_scene, a GLB": lambda: SceneImport().import_scene(web),
            "File > Import > FBX": lambda: bpy.ops.import_scene.fbx(filepath=delivery),
            "File > Import > glTF": lambda: bpy.ops.import_scene.gltf(filepath=web),
        }.items():
            with self.subTest(route=route):
                self._new()
                bring()
                self.assertEqual(self._maps(self._exporter()), dict([self.MODULE]))
                self._own()
                self.assertEqual(self._maps(self._exporter()), dict([self.OWN, self.MODULE]), "another baked")

    def test_a_scene_file_that_links_a_delivery(self):
        """What it links is that file's, its data node as well where the scene has one of
        its own. Bug (2026-12-29): the import gave the linked objects a new stamp in
        memory and not their list, which another of its name kept out of the scene."""
        delivery, own = self._delivery(self.MODULE), self._delivery(self.OWN)
        FbxUtils.import_fbx(delivery)
        module = self._save("module.blend")
        self._new()
        FbxUtils.import_fbx(own)
        self._brought(module, link=True)
        shot = self._save("shot.blend")
        self._new()
        came = EnvUtils.import_scene_file(shot)
        self.assertEqual(sorted(o.name for o in came if o.library), ["Crate", "data_export"])
        self._ships_both()
        bpy.ops.wm.open_mainfile(filepath=self._save("work.blend"))
        self._ships_both()

    def test_undone_and_redone_after_our_import(self):
        """A step holds the whole scene, so an object and its list never say two ids."""
        delivery = self._delivery(self.MODULE)
        FbxUtils.import_fbx(delivery)
        module = self._save("module.blend")
        for route, bring in {
            "import_fbx": lambda: FbxUtils.import_fbx(delivery),
            "import_scene_file": lambda: EnvUtils.import_scene_file(module),
        }.items():
            with self.subTest(route=route):
                self._new()
                self._own()
                bpy.ops.ed.undo_push(message="before")
                bring()
                bpy.ops.ed.undo_push(message="brought in")
                self._lit("Since")
                bpy.ops.ed.undo_push(message="since")
                for step in (*[bpy.ops.ed.undo] * 2, *[bpy.ops.ed.redo] * 2):
                    step()
                    has = "Crate" in bpy.data.objects
                    self.assertEqual(self._maps(self._exporter()), dict([self.OWN, self.MODULE][: 1 + has]))
                self.assertTrue(has)

    def test_a_module_deleted_ships_nothing(self):
        path = self._module("module.blend", self.MODULE)
        self._own()
        self._brought(path, link=False)
        bpy.data.objects.remove(bpy.data.objects["Crate"])
        for route, path in self._written():
            with self.subTest(route=route):
                self.assertEqual(self._maps(path), dict([self.OWN]))


class TestAWriteChangesNoStore(_Case):
    """A cancel in the restore that ended a write lost what it had not put back."""

    def setUp(self):
        super().setUp()
        self._reopened(*[self._lit(name, f"{name.lower()}.exr") for name in ("Wall", "Floor", "Roof")])
        self.scene = self._save("scene.blend")

    def _open(self):
        bpy.ops.wm.open_mainfile(filepath=self.scene)
        return self._stores()

    def _steps(self, stack, stop=None):
        """Count each step of a write that could change a store or ends one, and
        cancel at the *stop*-th: before it, and after it."""
        taken = []

        def step(name):
            taken.append(name)
            if len(taken) == stop:
                raise KeyboardInterrupt(name)

        def watched(owner, name):
            real = getattr(owner, name)

            def run(*args, **kwargs):
                step(f"before {name}")
                result = real(*args, **kwargs)
                step(f"after {name}")
                return result

            stack.enter_context(mock.patch.object(owner, name, run))

        for name in ("write", "remove", "write_module", "ensure_export", "ensure_internal"):
            watched(DataNodes, name)
        for name in ("stage", "publish", "end_export"):
            watched(FbxUtils, name)
        watched(ptk.FbxMedia, "state_records")
        return taken

    def test_a_cancel_at_any_step_leaves_every_store_as_it_was(self):
        for name, route in self._routes().items():
            self._open()
            with contextlib.ExitStack() as stack:
                steps = self._steps(stack)
                maps = self._maps(route([bpy.data.objects["Wall"]]))
                self.assertEqual(maps["Wall"], "wall.exr", name)
                self.assertEqual(len(maps), 3 if name == "Export Scene" else 1)
            after = self._stores()  # with what the route keeps for itself, a baseline
            self.assertGreater(len(steps), 3, name)
            for stop in range(1, len(steps) + 1):
                before = self._open()
                with self.subTest(route=name, step=steps[stop - 1], stop=stop), contextlib.ExitStack() as stack:
                    self._steps(stack, stop)
                    with contextlib.suppress(BaseException):
                        route([bpy.data.objects["Wall"]])
                now = self._stores()
                changed = {k for k in {*before, *now} if before.get(k) != now.get(k)}
                self.assertFalse([k for k in changed if "data_export" in k], (name, steps[stop - 1]))
                self.assertFalse([k for k in changed if now.get(k) != after.get(k)], (name, steps[stop - 1]))
                if steps[stop - 1] != "before end_export":
                    self.assertEqual(int(FbxUtils._export_depth), 0, (name, steps[stop - 1]))
                FbxUtils._export_depth = 0


class TestANodeThatIsGone(_Case):
    """Its entry is left out of a file and stays in the scene, for an undo that brings
    the node back. An export, or a save, dropped it for good."""

    BOTH = {"Wall": "wall.exr", "Floor": "floor.exr"}

    def setUp(self):
        super().setUp()
        self._reopened(self._lit("Wall", "wall.exr"), self._lit("Floor", "floor.exr", x=2.0))
        bpy.ops.ed.undo_push(message="baked")

    def _acts(self):
        return {**self._routes(), "a save": lambda: self._save("gone.blend")}

    def _changed(self, change, stated):
        for name, act in self._acts().items():
            with self.subTest(act=name):
                change()
                bpy.ops.ed.undo_push(message="changed")
                path = act()
                if name != "a save":
                    self.assertEqual(self._maps(path), stated)
                for _ in range(6):
                    if "Wall" in bpy.data.objects:
                        break
                    bpy.ops.ed.undo()
                self.assertIn("Wall", bpy.data.objects, "undone")
                self.assertEqual(self._maps(self._exporter()), self.BOTH)
                bpy.ops.ed.undo_push(message="again")

    def test_deleted_then_written_then_undone(self):
        self._changed(lambda: bpy.data.objects.remove(bpy.data.objects["Wall"]), {"Floor": "floor.exr"})

    def test_renamed_then_written_then_undone(self):
        def rename():
            bpy.data.objects["Wall"].name = "Wand"

        self._changed(rename, {"Wand": "wall.exr", "Floor": "floor.exr"})

    def test_a_node_made_since_under_the_name_inherits_nothing(self):
        bpy.data.objects.remove(bpy.data.objects["Wall"])
        self._lit("Wall")
        self.assertEqual(self._maps(self._exporter()), {"Floor": "floor.exr"})
        bpy.ops.wm.open_mainfile(filepath=self._save("another.blend"))
        self.assertEqual(self._maps(self._exporter()), {"Floor": "floor.exr"}, "saved and opened again")

    def test_a_missing_library_keeps_its_entry(self):
        self._new()
        module = self._module("module.blend", ("Crate", "crate.exr"))
        self._brought(module, link=True)
        entry = {"name": "Crate", "map": "own.exr", "scaleOffset": [1, 1, 0, 0]}
        SR.LIGHTMAPS.save(DataNodes, SR.LIGHTMAPS.make({"objects": [entry]}).payload)
        self._lit("Mine")
        self.assertEqual(self._maps(self._exporter())["Crate"], "own.exr")
        scene = self._save("assembly.blend")
        os.rename(module, f"{module}.away")
        bpy.ops.wm.open_mainfile(filepath=scene)
        self._exporter([bpy.data.objects["Mine"]])
        bpy.ops.wm.save_mainfile()
        os.rename(f"{module}.away", module)
        bpy.ops.wm.open_mainfile(filepath=scene)
        self.assertEqual(self._maps(self._exporter())["Crate"], "own.exr")


class TestAnObjectAnArtistCopied(_Case):
    """A copy carries the id of what it is made of, and is that object: a delivery's record
    of the one is the other's. Bug (2026-12-29): it was the first object's alone, so with
    that deleted it was gone for good."""

    def _meant(self, path, spec=SR.LIGHTMAPS, field="name"):
        """The objects of the file each entry of it points at, by the ids they carry."""
        at = {}
        for name, id in ptk.FbxFile.load(path).user_properties(SR.OBJECT_ID, named=True):
            at.setdefault(id.decode(), []).append(name)
        held = spec.pointers(ptk.FbxMedia.records(path).get(spec.key) or {})
        return sorted(sorted(at.get(entry.get(field + spec.ID), ())) for entry, of in held if of == field)

    @staticmethod
    def _copy(name, to, parent=None):
        """A copy of the object *name* and of what is under it."""
        node = bpy.data.objects[name]
        copy = node.copy()
        copy.name = to
        copy.parent = parent
        bpy.context.scene.collection.objects.link(copy)
        for child in node.children:
            TestAnObjectAnArtistCopied._copy(child.name, child.name, copy)
        bpy.context.view_layer.update()
        return copy

    def test_beside_its_original_and_with_that_deleted(self):
        path = self._delivery(("fan", "fan.exr"))
        routes = {"import_fbx": FbxUtils.import_fbx, "File > Import": lambda p: bpy.ops.import_scene.fbx(filepath=p)}
        for route, bring in routes.items():
            for saved in (False, True):
                with self.subTest(route=route, saved=saved):
                    self._new()
                    bring(path)
                    for name in ("c1", "c2"):
                        self._copy("fan", name)
                    bpy.ops.ed.undo_push(message="copied")
                    self.assertEqual(self._meant(self._exporter()), [["c1"], ["c2"], ["fan"]], "an entry of each, for each has an id")
                    bpy.data.objects.remove(bpy.data.objects["fan"])
                    if saved:
                        self._save("copies.blend")
                    self._lit("fan", x=9.0)  # another object of the old name
                    bpy.ops.ed.undo_push(message="another")
                    self.assertEqual(self._meant(self._exporter()), [["c1"], ["c2"]])
                    bpy.ops.ed.undo()
                    self.assertEqual(self._meant(self._exporter()), [["c1"], ["c2"], ["fan"]], "undone")
                    bpy.ops.wm.open_mainfile(filepath=self._save("undone.blend"))
                    self.assertEqual(self._meant(self._exporter()), [["c1"], ["c2"], ["fan"]], "saved and opened")

    def test_of_a_delivery_that_is_here_twice(self):
        path = self._delivery(("fan", "fan.exr"))
        for _ in range(2):
            FbxUtils.import_fbx(path)
        self._copy("fan", "copy")
        self.assertEqual(self._meant(self._exporter()), [["copy"], ["fan"], ["fan.001"]])
        bpy.data.objects.remove(bpy.data.objects["fan"])
        self.assertEqual(self._meant(self._exporter()), [["copy"], ["fan.001"]])

    def test_out_of_the_library_it_was_linked_from(self):
        path = self._delivery(("fan", "fan.exr"))
        FbxUtils.import_fbx(path)
        module = self._save("module.blend")
        self._new()
        self._brought(module, link=True)
        self._copy("fan", "copy")
        self.assertEqual(self._meant(self._exporter()), [["copy"], ["fan"]])
        shot = self._save("shot.blend")
        self._new()
        EnvUtils.import_scene_file(shot)
        self.assertEqual(self._meant(self._exporter()), [["copy"], ["fan"]], "its list is the library's still")
        # Bug (2026-12-29): with the library away the copy got a stamp of its own, for
        # nothing in the file held the old one, and the library back spoke for it no more.
        os.rename(module, f"{module}.away")
        self._new()
        EnvUtils.import_scene_file(shot)
        work = self._save("work.blend")
        os.rename(f"{module}.away", module)
        bpy.ops.wm.open_mainfile(filepath=work)
        self.assertEqual(self._meant(self._exporter()), [["copy"], ["fan"]], "the library was away meanwhile")

    def test_a_fade_no_copy_was_given(self):
        """One id on both left it out of the file: no id told the one that fades."""
        FbxUtils.import_fbx(self._delivery(("fan", "fan.exr")))
        self._copy("fan", "copy")
        fan = bpy.data.objects["fan"]
        RenderEffects.create(objects=[fan], mode="attribute")
        RenderEffects.key_fade([fan], start=5, end=20, direction="in")
        path = self._exporter()
        self.assertEqual(self._meant(path), [["copy"], ["fan"]])
        self.assertEqual(self._meant(path, SR.VISIBILITY, "target"), [["fan"]])

    def test_a_chain_copied_whole(self):
        """Its levels by the group each is under, whichever computes the record."""
        levels = [self._lit(name, "fan.exr") for name in ("a", "b")]
        bpy.context.view_layer.objects.active = levels[0]
        levels[0].modifiers.new("fine", "SUBSURF")
        group = LodUtils.create_group(levels, name="fan")
        LightmapRecords.refresh_export_metadata()
        names = sorted(child.name for child in group.children)
        path = self._exporter()
        self._new()
        FbxUtils.import_fbx(path)
        for child in self._copy("fan", "copy").children:
            child.name = f"copy_{child.name.partition('.')[0].partition('_')[2]}"
        path = self._exporter()
        self.assertEqual([at for each in self._meant(path, SR.LODS) for at in each], ["copy", "fan"])
        self.assertEqual([len(at) for at in self._meant(path)], [1] * 2 * len(names), "a map of each")
        held = ptk.FbxMedia.records(path)
        lit = [entry["name_id"] for entry in held["lightmaps"]["objects"]]
        self.assertEqual(sorted(id for group in held["lods"]["groups"] for id in group["levels_id"]), sorted(lit), "the group's own")
        for name in names:
            bpy.data.objects.remove(bpy.data.objects[name])
        bpy.data.objects.remove(bpy.data.objects["fan"])
        path = self._exporter()
        self.assertEqual((self._meant(path, SR.LODS), [len(at) for at in self._meant(path)]), ([["copy"]], [1] * len(names)))


class TestAFileStatesWhatItShips(_Case):
    def test_another_object_of_the_name_is_not_it(self):
        """A linked object and one of the scene's own may share a name: the one that
        is not baked shipped the other one's lightmap."""
        module = self._module("module.blend", ("Body", "body.exr"))
        self._brought(module, link=True)
        mine = self._lit("Body")
        self.assertEqual(mine.name, "Body")
        for name, route in self._routes().items():
            with self.subTest(route=name):
                both = {"Body_L_module.blend": "body.exr"} if name == "Export Scene" else {}
                self.assertEqual(self._maps(route([mine])), both)

    def test_a_selection_without_the_data_node_says_what_the_file_lacks(self):
        """Such a file states no record, and nothing told. Fixed: 2026-12-27"""
        self._reopened(self._lit("Crate", "crate.exr"))
        bpy.ops.object.select_all(action="DESELECT")
        bpy.data.objects["Crate"].select_set(True)
        for alone in (True, False):
            with self.subTest(selection=alone), self.assertLogs("blendertk.env_utils.fbx_utils", "INFO") as logs:
                logging.getLogger("blendertk.env_utils.fbx_utils").info("begin")
                EnvUtils.export_scene(self._path(), "fbx", selection_only=alone)
                self.assertEqual(any("(Lightmap Baker)" in line for line in logs.output), alone, logs.output)

    def test_a_baked_linked_object_is_stated_by_the_name_its_file_has(self):
        """Its marks still on it, beside one of the scene's own of its name: stated by
        the name both have, which is the other one's in the file."""
        self._lit("Body", "body.exr")
        module = self._save("module.blend")
        self._new()
        self._brought(module, link=True)
        self._lit("Body")
        lit = {"Body_L_module.blend": "body.exr"}
        self.assertEqual(self._maps(self._handoff()), lit)
        LightmapRecords.refresh_export_metadata()
        for route in ("stored", "saved and opened"):
            with self.subTest(route):
                self.assertEqual(self._maps(self._handoff()), lit)
                self.assertEqual(self._maps(self._glb()), lit)
                self.assertEqual(DataNodes.settle_nodes(), [], "each still names its node")
            bpy.ops.wm.open_mainfile(filepath=self._save("assembly.blend"))

    def test_a_linked_light_beside_one_of_its_name_keeps_its_own_statement(self):
        """Both were named alike in a GLB, and an FBX named one as nothing stated it."""

        def lamp(watts):
            bpy.ops.object.light_add(type="POINT")
            bpy.context.active_object.name, bpy.context.active_object.data.energy = "Lamp", watts

        lamp(300.0)
        module = self._save("module.blend")
        self._new()
        self._brought(module, link=True)
        lamp(100.0)
        document = self._document(self._glb())
        shown = {}
        for node in document["nodes"]:
            for held in (node, *(document["nodes"][i] for i in node.get("children", ()))):
                if "KHR_lights_punctual" in held.get("extensions", {}) and "Lamp" in node["name"]:
                    index = held["extensions"]["KHR_lights_punctual"]["light"]
                    light = document["extensions"]["KHR_lights_punctual"]["lights"][index]
                    shown.setdefault(node["name"].removesuffix("_light"), light["intensity"])
        self.assertEqual(set(shown), {"Lamp", "Lamp_L_module.blend"})
        self.assertAlmostEqual(shown["Lamp_L_module.blend"] / shown["Lamp"], 3.0, places=3)
        path = FbxUtils.export(self._path(), self._tops(), object_types={"LIGHT", "EMPTY"})
        report = FbxUtils.state_lights(path)
        self.assertEqual((len(report["stated"]), report["ambiguous"]), (2, []), report)

    def test_a_linked_modules_record_ships_only_what_the_file_holds(self):
        module = self._module("module.blend", ("Crate", "crate.exr"), ("Lid", "lid.exr"))
        self._brought(module, link=True)
        self._lit("Mine")
        for route, path in self._written("Crate", "Mine"):
            with self.subTest(route=route):
                self.assertEqual(self._maps(path), {"Crate": "crate.exr"})


class TestADeliveredPlane(_Case):
    """A delivery opened again has the plane, its stamps and its images, and no rig:
    what the rig was, and every length, is in the stored entry. A write states that
    one, with the images as the plane reads them now."""

    #: What differs between two hosts' stamps of one plane: every length.
    LENGTHS = ("sourceSize", "groundHeight", "footprintRadius", "objectHeight", "fadeHeight")
    EXTENT = ptk.ShadowRecord.HORIZON_EXTENT

    def _project(self, name):
        folder = os.path.join(self.root, name)
        os.makedirs(folder, exist_ok=True)
        self._new()
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "scene.blend"))
        return folder

    def _deliver(self, *names, pack=False):
        """The file of a scene of rigs of *names*, and what it states, opened again in
        a project of its own."""
        self._project(f"rigs{self._files}")
        for x, name in enumerate(names):
            cube = self._lit(name, x=x * 6.0)
            cube.location.z, cube.scale.x = 0.5, 1.0 + x
            bpy.context.view_layer.update()
            ShadowRig.create([cube], texture_res=32, rig_type="horizon", horizon_size=16, horizon_spans=2)
        if pack:
            ShadowRig.pack_atlas()
        path = self._exporter()
        stated = self._planes(path)
        self._open(path)
        return path, stated

    def _open(self, path):
        self.folder = self._project(f"next{self._files}")
        ptk.FbxMedia.extract(path, self.folder)  # the stock import takes a material's alone
        bpy.ops.import_scene.fbx(filepath=path)
        (plane, *_rest) = ShadowRig.find_shadow_planes()
        self.assertIsNone(ShadowRig._rig_links(plane)[1], "no rig comes with it")

    def _planes(self, path, route="Scene Exporter"):
        """``{plane: entry}`` the file states, each image it names held to be in the
        Scene Exporter's; the other routes leave the maps to what sends the file."""
        entries = (self._stated(path, SR.SHADOWS) or {}).get("planes", [])
        if route == "Scene Exporter":
            held = {media["name"] for media in ptk.FbxMedia.embedded(path)}
            self.assertFalse({e[b]["texture"] for e in entries for b in ("horizon", "silhouette")} - held)
        return {entry["name"]: entry for entry in entries}

    @staticmethod
    def _numbers(entries):
        """*entries* without what an image is called."""
        out = {}
        for name, entry in entries.items():
            entry = out[name] = json.loads(json.dumps(entry))
            for block in (entry["horizon"], entry["silhouette"], entry["silhouette"].get("atlas") or {}):
                block.pop("texture", None)
        return out

    def _ships(self, expected):
        """Every route states *expected*, whatever the images are called."""
        for route, path in self._written():
            with self.subTest(route=route):
                self.assertEqual(self._numbers(self._planes(path, route)), self._numbers(expected))

    @staticmethod
    def _plane(name="Box_shadow"):
        return bpy.data.objects[name]

    def test_it_ships_as_it_was_delivered(self):
        _path, stated = self._deliver("Box")
        self.assertTrue(stated["Box_shadow"]["source"])
        self.assertNotIn(SR.SHADOWS.key, FbxUtils.publish().noted, "no rig to bake its map again from")
        self._ships(stated)

    def test_the_stamps_of_another_host_are_not_read_as_this_ones(self):
        """Maya's are in centimeters and its frame is turned: read as Blender's, the
        shadow grew a hundred times and flipped."""
        _path, stated = self._deliver("Box")
        for name in (*self.LENGTHS, *self.EXTENT):
            self._plane()[name] = self._plane()[name] * 100.0
        self._ships(stated)

    def test_a_dial_turned_since_ships(self):
        _path, stated = self._deliver("Box")
        plane, entry = self._plane(), stated["Box_shadow"]
        plane["shadowIntensity"], plane["fadeHeight"] = 0.25, plane["fadeHeight"] * 2
        entry.update(intensity=0.25, fade_height=entry["fade_height"] * 2)
        for route, path in self._written():
            with self.subTest(route=route):
                shipped, wanted = (self._numbers(each)["Box_shadow"] for each in (self._planes(path, route), stated))
                self.assertAlmostEqual(shipped.pop("fade_height"), wanted.pop("fade_height"), places=6)
                self.assertEqual(shipped, wanted)

    def test_a_missing_image_drops_nothing(self):
        """The file then states a map it does not hold, as it did when delivered."""
        _path, stated = self._deliver("Box")
        for folder, _dirs, names in os.walk(self.root):
            for name in names:
                if name.lower().endswith(".png"):
                    os.remove(os.path.join(folder, name))
        for name, route in self._routes().items():
            with self.subTest(route=name):
                (entry,) = self._stated(route(), SR.SHADOWS)["planes"]
                self.assertEqual(self._numbers({"Box_shadow": entry}), self._numbers(stated))

    def test_packed_and_unpacked_since(self):
        _path, stated = self._deliver("Box", "Cone")
        apart = self._numbers(stated)
        ShadowRig.pack_atlas()
        for route, path in self._written():
            with self.subTest(route=route):
                packed = self._planes(path, route)
                self.assertEqual(len({e["horizon"]["texture"] for e in packed.values()}), 1, "one atlas")
                self.assertEqual(len({tuple(e["horizon"]["rect"]) for e in packed.values()}), 2)
                for name, entry in self._numbers(packed).items():
                    entry["horizon"].pop("rect"), entry["silhouette"].pop("atlas")
                    was = json.loads(json.dumps(apart[name]))
                    was["horizon"].pop("rect", None), was["silhouette"].pop("atlas", None)
                    self.assertEqual(entry, was)
        ShadowRig.unpack_atlas()
        self._ships(stated)

    def test_a_packed_delivery_unpacked_since(self):
        _path, stated = self._deliver("Box", "Cone", pack=True)
        self._ships(stated)
        ShadowRig.unpack_atlas()
        for entry in stated.values():
            entry["silhouette"].pop("atlas")
        self._ships(stated)  # no map of its own came with it: its tile of the one that did

    def test_another_image_put_on_the_material_by_hand(self):
        _path, stated = self._deliver("Box")
        mine = os.path.join(self.folder, "mine.png")
        shutil.copyfile(ShadowRig._plane_texture_path(self._plane()), mine)
        for material in self._plane().data.materials:
            for node in material.node_tree.nodes:
                if node.type == "TEX_IMAGE":
                    node.image = bpy.data.images.load(mine)
        for route, path in self._written():
            with self.subTest(route=route):
                entry = self._planes(path, route)["Box_shadow"]
                self.assertEqual(os.path.splitext(entry["silhouette"]["texture"])[0], "mine")
                self.assertEqual(entry["horizon"], stated["Box_shadow"]["horizon"])

    def test_a_plane_with_no_stored_entry_states_its_stamps(self):
        self._deliver("Box")
        SR.SHADOWS.clear(DataNodes)
        for route, path in self._written():
            with self.subTest(route=route):
                entry = self._planes(path, route)["Box_shadow"]
                self.assertEqual(entry["source"], "")
                self.assertIn("horizon", entry)

    def test_a_third_and_a_fourth_trip(self):
        path, stated = self._deliver("Box")
        for _trip in range(3):
            path = self._exporter()
            self.assertEqual(self._numbers(self._planes(path)), self._numbers(stated))
            self._open(path)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    report_suite(__name__)
