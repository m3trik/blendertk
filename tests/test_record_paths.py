# !/usr/bin/python
# coding=utf-8
"""Which object a delivery's records point at, in Blender.

Whoever makes a record states where each object is beside its name, and the file's
writer gives the id to that object alone, wherever Blender's exporter hangs it, and
to none like it where it was left out of the write. Mirror of mayatk's
``tests/test_record_paths.py``.
"""

import json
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

from blendertk.edit_utils.lods import LodUtils  # noqa: E402
from blendertk.env_utils.fbx_utils import FbxUtils  # noqa: E402
from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter  # noqa: E402
from blendertk.env_utils.usd import UsdUtils  # noqa: E402
from blendertk.env_utils.web_export import LightmapWebExport  # noqa: E402
from blendertk.mat_utils.render_opacity.render_effects import RenderEffects  # noqa: E402
from blendertk.node_utils.data_nodes import DataNodes  # noqa: E402
from blendertk.rig_utils.articulated_rig import ArticulatedRig  # noqa: E402
from blendertk.rig_utils.shadow_rig import ShadowRig  # noqa: E402

SR = ptk.SceneRecords


class TestRecordPaths(unittest.TestCase):
    def setUp(self):
        store = ptk.TempArtifacts.scoped("btk_record_paths")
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
    def _empty(name, parent=None):
        node = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(node)
        node.parent = parent
        return node

    @staticmethod
    def _cube(name, parent=None, x=0.0):
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x, 0, 0))
        cube = bpy.context.active_object
        cube.name = cube.data.name = name
        cube.parent = parent
        bpy.context.view_layer.update()
        return cube

    def _group(self, parent, name="chair"):
        """A LOD group of two levels under *parent*."""
        levels = [self._cube("a", parent), self._cube("b", parent)]
        bpy.context.view_layer.objects.active = levels[0]
        levels[0].modifiers.new("fine", "SUBSURF")
        return LodUtils.create_group(levels, name=name)

    def _rig(self, name, *bones):
        """An armature of *bones*, each under the one before."""
        armature = bpy.data.objects.new(name, bpy.data.armatures.new(name))
        bpy.context.scene.collection.objects.link(armature)
        bpy.context.view_layer.objects.active = armature
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for n, bone in enumerate(bones):
            made = armature.data.edit_bones.new(bone)
            made.head, made.tail, made.parent = (0, 0, n), (0, 0, n + 1), above
            above = made
        bpy.ops.object.mode_set(mode="OBJECT")
        return armature

    @staticmethod
    def _hang(node, armature, bone):
        node.parent, node.parent_type, node.parent_bone = armature, "BONE", bone
        bpy.context.view_layer.update()

    def _shadowed(self, light):
        """A crate, its shadow and the shadow's *light*; every object but the data nodes."""
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.root, "scene.blend"))
        ShadowRig.create([self._cube("crate", x=4.0)], light_pos=(5, 5, 10), texture_res=16, source_name="key")
        bpy.data.objects["key"].name = light
        return [o for o in bpy.context.scene.objects if not o.name.startswith("data_")]

    def _library(self, *objects):
        """*objects* as a file's collection ``asset``, linked into a new scene."""
        asset = bpy.data.collections.new("asset")
        bpy.context.scene.collection.children.link(asset)
        for node in objects:
            for held in list(node.users_collection):
                held.objects.unlink(node)
            asset.objects.link(node)
        path = os.path.join(self.root, "asset.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        self._new()
        with bpy.data.libraries.load(path, link=True) as (_there, here):
            here.collections = ["asset"]
        return here.collections[0]

    @staticmethod
    def _fade(node):
        RenderEffects.create(objects=[node], mode="attribute")
        RenderEffects.key_fade([node], start=5, end=20, direction="in")

    # ---- the files
    def _write(self, *objects, kind="fbx"):
        """A write of *objects* (default: all but the data nodes)."""
        self._files += 1
        name = f"file{self._files}"
        path = os.path.join(self.root, f"{name}.{'usdz' if kind == 'usd' else kind}")
        chosen = list(objects) or [o for o in bpy.context.scene.objects if not o.name.startswith("data_")]
        if kind == "glb":
            LightmapWebExport().export_glb(path, objects=chosen if objects else None)
        else:
            SceneExporter(log_level="ERROR").perform_export(
                export_dir=self.root,
                objects=lambda: chosen,
                output_name=name,
                tasks={"export_data_node": True, "output_format": kind},
            )
        self.assertTrue(os.path.isfile(path), path)
        return path

    def _pointed(self, path):
        """``{(record, field, name): the name, in the file, of what it points
        at}``, ``None`` for a name with no id."""
        extension = os.path.splitext(path)[1]
        records, at = {".fbx": self._fbx, ".glb": self._glb, ".usdz": self._usd}[extension](path)
        found = {}
        for key, payload in records.items():
            spec = SR.by_key(key)
            for entry, field in spec.pointers(payload) if spec else ():
                names, ids = entry[field], entry.get(f"{field}_id")
                self.assertNotIn(f"{field}_path", entry, "the writer takes it off")
                pairs = zip(names, ids or [None] * len(names)) if isinstance(names, list) else [(names, ids)]
                found.update({(key, field, name): at.get(id) for name, id in pairs})
        return found

    @staticmethod
    def _fbx(path):
        with open(path, "rb") as fh:
            _version, roots, _fid, _magic = ptk.FbxMedia._load(fh.read())
        graph = ptk.FbxMedia._model_graph(*(next(r for r in roots if r.name == n) for n in (b"Objects", b"Connections")))
        at = {}
        for uid, model in graph["records"].items():
            block = ptk.FbxMedia._find_properties(model)
            for head in map(ptk.FbxMedia._scalars, block.children if block is not None else ()):
                if head[0] == SR.OBJECT_ID.encode():
                    at[head[4].decode()] = graph["names"][uid]
        return ptk.FbxMedia.records(path), at

    @staticmethod
    def _glb(path):
        gltf = ptk.GlbReader.load(path).gltf
        keys = [spec.key for spec in SR.all()]
        held = {key: (gltf.get("extras") or {}).get(key) or SR.glb_held(gltf, [key]).get(key) for key in keys}
        nodes = {(node.get("extras") or {}).get(SR.OBJECT_ID): node["name"] for node in gltf["nodes"]}
        nodes.pop(None, None)
        return {key: payload for key, payload in held.items() if payload}, nodes

    @staticmethod
    def _usd(path):
        from pxr import Usd

        at, stage = {}, Usd.Stage.Open(path)
        switched = [prim for prim in stage.Traverse() if prim.GetVariantSets().HasVariantSet("LOD")]
        for level in ("LOD0", "LOD1"):  # a group shows one of its levels
            for group in switched:
                group.GetVariantSets().SetSelection("LOD", level)
            for prim in stage.TraverseAll():
                names = (SR.OBJECT_ID, "data_export_joints", "blender:object_name")
                held = {n: prim.GetAttribute(f"userProperties:{n}").Get() for n in names}
                at.update({held[SR.OBJECT_ID]: held[names[2]] or prim.GetName()} if held[SR.OBJECT_ID] else {})
                joints = json.loads(held["data_export_joints"] or "{}")
                at.update({id: joint.rpartition("/")[2] for id, joint in joints.items()})
        return ptk.UsdDelivery.records(path), at

    # ---- a delivery brought in
    @staticmethod
    def _state(node, number, **fields):
        """The stored lightmaps entry of *node*, which carries an id; its map says whose it is."""
        node[SR.OBJECT_ID] = f"abc.{number}"
        lineage = [node.name] if node.parent is None else [node.parent.name, node.name]
        entry = {"name": node.name, "scaleOffset": [1, 1, 0, 0], "hierarchy": lineage, "name_id": f"abc.{number}"}
        return {**entry, "map": f"{number}.exr", **fields}

    @staticmethod
    def _store(record, **payload):
        record.save(DataNodes, record.make(payload).payload)

    def _bring(self, path):
        """Import the file at *path*, as a person does."""
        if path.endswith(".fbx"):
            bpy.ops.import_scene.fbx(filepath=path)
        elif path.endswith(".glb"):
            bpy.ops.import_scene.gltf(filepath=path)
        else:
            bpy.ops.wm.usd_import(filepath=path)

    def _baked(self, path):
        """``{an entry's map: the object it points at}`` of the lightmaps in *path*."""
        records, at = {".fbx": self._fbx, ".glb": self._glb, ".usdz": self._usd}[os.path.splitext(path)[1]](path)
        return {entry["map"]: at.get(entry.get("name_id")) for entry in records["lightmaps"]["objects"]}

    # ---- the tests
    def test_an_effect_left_out_gives_its_id_to_none_like_it(self):
        """Bug (2026-12-27): ``fan`` was left out, and ``room:fan``, which a loose
        reading of names takes for it, took its id."""
        self._fade(self._cube("fan"))
        like, other = self._cube("room:fan", x=3.0), self._cube("fan.001", x=6.0)
        self._fade(other)
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                left = self._pointed(self._write(like, other, kind=kind))
                self.assertIsNone(left.get(("render_effects", "target", "fan")), left)
                whole = self._pointed(self._write(kind=kind))
                self.assertEqual(whole["render_effects", "target", "fan"], "fan")

    def test_a_shadows_light_left_out_and_what_was_written(self):
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.root, "scene.blend"))
        crate = self._cube("crate")
        ShadowRig.create([crate], light_pos=(5, 5, 10), texture_res=16, source_name="lamp")
        self._empty("room:lamp")
        objects = [o for o in bpy.context.scene.objects if not o.name.startswith("data_")]
        (plane,) = (o.name for o in objects if o.name.endswith("_shadow"))
        for kind in ("fbx", "usd"):
            with self.subTest(kind):
                whole = self._pointed(self._write(*objects, kind=kind))
                self.assertEqual(whole["shadows", "source", "lamp"], "lamp")
                self.assertEqual(whole["shadows", "name", plane], plane)
                left = self._pointed(self._write(*(o for o in objects if o.name != "lamp"), kind=kind))
                self.assertIsNone(left["shadows", "source", "lamp"], left)

    def test_each_lod_group_and_its_levels(self):
        chair, _stool = (self._group(self._empty(f"{name}s"), name) for name in ("chair", "stool"))
        for kind in ("fbx", "usd"):
            with self.subTest(kind):
                found = self._pointed(self._write(kind=kind))
                lods = {name: at for (key, _field, name), at in found.items() if key == "lods"}
                self.assertEqual(len(lods), 6, lods)
                self.assertEqual(lods, {name: name for name in lods})
                alone = self._pointed(self._write(chair, *chair.children, kind=kind))
                self.assertEqual(alone["lods", "name", "chair"], "chair")

    def test_a_parent_the_exporter_leaves_out_or_hangs_it_from(self):
        """A write of the child alone drops its parent; one carried by a bone hangs
        under it in the file."""
        room = self._empty("Room")
        fan = self._cube("fan", room)
        self._fade(fan)
        held = self._cube("held")
        self._hang(held, self._rig("Rig", "hip", "knee"), "knee")
        self._fade(held)
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                alone = self._pointed(self._write(fan, kind=kind))
                self.assertEqual(alone["render_effects", "target", "fan"], "fan")
                whole = self._pointed(self._write(kind=kind))
                self.assertEqual(whole["render_effects", "target", "fan"], "fan")
                self.assertEqual(whole["render_effects", "target", "held"], "held")

    def test_a_rigs_joints_and_the_parts_they_carry(self):
        base, arm = self._cube("Base"), self._cube("Arm", x=2.0)
        hinge = {"link": 1, "parent": 0, "type": "hinge", "position": [1, 0, 0], "aim": [1, 0, 0], "normal": [0, 0, 1]}
        rig = ArticulatedRig.create([base, arm], [hinge], name="arm")
        self.assertNotIn("name_path", rig.record()["joints"][0], "a solver reads none")
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                found = self._pointed(self._write(kind=kind))
                rigged = {field: (name, at) for (key, field, name), at in found.items() if key == "articulation"}
                self.assertEqual(rigged["node"], ("Arm", "Arm"))
                self.assertEqual(rigged["name"][0], rigged["name"][1])

    def test_a_part_named_as_its_bone_and_a_bone_named_as_a_light_left_out(self):
        """Bugs (2026-12-28): the part ``Door`` of the bone ``Door`` had no id, and the bone
        ``Lamp`` was given that of the light ``Lamp`` it carries, which the write left out."""
        rig = self._rig("Rig", "Base", "Door", "Lamp")
        door = self._cube("Door")
        self._hang(door, rig, "Door")
        self._fade(door)
        objects = self._shadowed("Lamp")
        self._hang(bpy.data.objects["Lamp"], rig, "Lamp")
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                path = self._write(*objects, kind=kind)
                whole = self._pointed(path)
                self.assertEqual(whole["render_effects", "target", "Door"], "Door")
                self.assertEqual(whole["shadows", "source", "Lamp"], "Lamp")
                if kind == "glb":
                    nodes = {(n.get("extras") or {}).get(SR.OBJECT_ID): n for n in ptk.GlbReader.load(path).gltf["nodes"]}
                    records = self._glb(path)[0]
                    self.assertIn("mesh", nodes[records["render_effects"]["curves"][0]["target_id"]], "the part")
                if kind == "glb":  # the others write what is under an object that ships
                    left = self._pointed(self._write(*(o for o in objects if o.name != "Lamp"), kind=kind))
                    self.assertIsNone(left["shadows", "source", "Lamp"], left)

    def test_an_object_a_file_only_spells_alike_is_not_it(self):
        """Bug (2026-12-28): a USD spells ``room:lamp`` as ``lamp`` and ``lamp.001`` as
        ``lamp_001``, so another object of that name took the id of the light left out, or
        of the light beside it."""
        for light, other in (("room:lamp", "lamp"), ("lamp.001", "lamp_001")):
            self._new()
            objects = [*self._shadowed(light), self._empty(other)]
            for kind in ("fbx", "usd", "glb"):
                with self.subTest(kind, light=light):
                    both = self._pointed(self._write(*objects, kind=kind))
                    self.assertEqual([at for (_key, field, _name), at in both.items() if field == "source"], [light])
                    left = self._pointed(self._write(*(o for o in objects if o.name != light), kind=kind))
                    self.assertEqual([at for (_key, field, _name), at in left.items() if field == "source"], [None])

    def test_a_librarys_collection_an_empty_shows(self):
        """Its objects hang under the Empty in the file. Bug (2026-12-28): none had an id."""
        fan = self._cube("fan")
        self._fade(fan)
        asset = self._library(fan)
        placed = self._empty("placed")
        placed.instance_type, placed.instance_collection = "COLLECTION", asset
        bpy.context.view_layer.update()
        found = self._pointed(self._write(kind="glb"))  # an FBX names each copy by a number of its own
        self.assertEqual(found["render_effects", "target", "fan"], "fan")
        places = {}
        UsdUtils.export(os.path.join(self.root, "a.usda"), selection_only=False, single_root=True, places=places)
        self.assertEqual(sorted(places.values()), ["||fan", "||placed"], places)

    def test_a_librarys_object_beside_this_files_own_of_the_name(self):
        """Bug (2026-12-28): in a USD both prims bear the one name, and neither had an id."""
        room = self._empty("Room")
        self._fade(self._cube("fan", room))
        asset = self._library(room, *room.children)
        bpy.context.scene.collection.children.link(asset)
        self._fade(self._cube("fan", x=5.0))
        path = self._write(kind="usd")
        from pxr import Usd

        stage = Usd.Stage.Open(path)
        top = str(stage.GetDefaultPrim().GetPath())
        ids = {prim: stage.GetPrimAtPath(f"{top}/{prim}").GetAttribute(f"userProperties:{SR.OBJECT_ID}").Get() for prim in ("fan", "Room/fan")}
        curves = ptk.UsdDelivery.records(path)["render_effects"]["curves"]
        self.assertEqual({curve.get("target_id") for curve in curves}, set(ids.values()))
        self.assertEqual(len(set(ids.values()) - {None}), 2)

    def test_a_librarys_object_beside_an_empty_of_its_parents_name(self):
        """Bug (2026-12-28): which ``Room`` a prim was could not be told, which read as the
        scene's root, so the library's ``fan`` was given the id of this file's own."""
        room = self._empty("Room")
        self._cube("fan", room)
        asset = self._library(room, *room.children)
        bpy.context.scene.collection.children.link(asset)
        self._empty("Room")
        self._fade(self._cube("fan", x=5.0))
        path = self._write(kind="usd")
        from pxr import Usd

        stage = Usd.Stage.Open(path)
        (curve,) = ptk.UsdDelivery.records(path)["render_effects"]["curves"]
        marks = ((prim, prim.GetAttribute(f"userProperties:{SR.OBJECT_ID}").Get()) for prim in stage.TraverseAll())
        found = [prim.GetPath().pathString.split("/")[2:] for prim, id in marks if id == curve["target_id"]]
        self.assertEqual(found, [["fan"]])

    def test_a_delivery_brought_in_beside_an_object_of_the_name(self):
        """Bug (2026-12-28): the record it brought gave its lightmap to the scene's own
        object that stood where the imported one had, and none to that one."""
        brought = {}
        self._store(SR.LIGHTMAPS, objects=[self._state(self._cube("fan", self._empty("Room")), 1), self._state(self._cube("lamp"), 2)])
        for kind in ("fbx", "usd", "glb"):
            brought[kind] = self._write(kind=kind)
        for came, path in brought.items():
            self._new()
            self._cube("fan", self._empty("Room"))
            self._cube("lamp")
            own = set(bpy.data.objects)
            self._bring(path)
            come = {o.name.partition(".")[0]: o.name for o in set(bpy.data.objects) - own}
            for kind in ("fbx", "usd", "glb"):
                with self.subTest(came=came, written=kind):
                    self.assertEqual(self._baked(self._write(kind=kind)), {"1.exr": come["fan"], "2.exr": come["lamp"]})

    def test_a_delivery_that_names_two_objects_alike(self):
        """Maya's: a ``fan`` in each of two rooms, one of which Blender numbers. Bug
        (2026-12-28): both entries were the first room's."""
        fans = [self._cube("fan", self._empty(room)) for room in ("RoomA", "RoomB")]
        entries = [self._state(fan, n, name="fan", hierarchy=[fan.parent.name, "fan"]) for n, fan in enumerate(fans, 1)]
        lamps = [{key: entry[key] for key in ("name", "hierarchy", "name_id")} for entry in entries]
        probe = {"map": "p.exr", "position": [0, 0, 0], "box": {"min": [0, 0, 0], "max": [1, 1, 1]}}
        self._store(SR.LIGHTMAPS, objects=entries, probe={**probe, "highlights": [{"map": "h.exr", "objects": lamps}]})
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                path = self._write(kind=kind)
                self.assertEqual(self._baked(path), {"1.exr": "fan", "2.exr": "fan.001"})
                records = ptk.UsdDelivery.records(path) if kind == "usd" else (self._fbx if kind == "fbx" else self._glb)(path)[0]
                maps = records["lightmaps"]
                self.assertEqual([entry["hierarchy"][-2] for entry in maps["objects"]], ["RoomA", "RoomB"])
                pointed = [[entry["name_id"] for entry in held] for held in (maps["objects"], maps["probe"]["highlights"][0]["objects"])]
                self.assertEqual(*pointed)

    def test_the_bones_of_a_delivery_brought_in(self):
        """A bone carries its id too, in an FBX or a GLB; a USD's skeleton lists its joints'."""
        rig = self._rig("Rig", "hip", "knee")
        leg = self._cube("leg", rig)
        leg.vertex_groups.new(name="knee").add(range(8), 1.0, "REPLACE")
        leg.modifiers.new("Armature", "ARMATURE").object = rig
        unit = {"t": [0, 0, 0], "q": [0, 0, 0, 1]}
        joint = {**unit, "anchor": unit, "rotate_order": "xyz", "channels": []}
        joints = [{"name": name, "parent": n - 1, **joint} for n, name in enumerate(("hip", "knee"))]
        self._store(SR.ARTICULATION, rigs=[{"name": "leg", "joints": joints, "grab": []}])
        brought = {kind: self._write(kind=kind) for kind in ("fbx", "usd", "glb")}
        for came, path in brought.items():
            self._new()
            self._rig("Rig", "hip", "knee")
            self._bring(path)
            carried = [place for places in DataNodes.nodes_carrying().values() for place in places]
            self.assertEqual([place for place in carried if place.startswith("Rig|")], [])
            for kind in ("fbx", "usd", "glb"):
                with self.subTest(came=came, written=kind):
                    records, at = {"fbx": self._fbx, "usd": self._usd, "glb": self._glb}[kind](self._write(kind=kind))
                    (rig,) = records["articulation"]["rigs"]
                    self.assertEqual([at.get(joint.get("name_id")) for joint in rig["joints"]], ["hip", "knee"])

    def test_a_name_that_holds_what_parts_a_path(self):
        """Bug (2026-12-28): ``c|d`` was read as ``d`` under ``c``, so ``d`` had no id."""
        above = self._empty("a|b")
        for name in ("c|d", "d"):
            self._fade(self._cube(name, above))
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                found = self._pointed(self._write(kind=kind))
                self.assertEqual([found["render_effects", "target", name] for name in ("c|d", "d")], ["c|d", "d"])

    def test_objects_a_usd_spells_alike_fade_each_at_its_own_time(self):
        """Bug (2026-12-29): a fade was joined to a prim by its name as the file spells it,
        so the fades of ``lamp.001`` and ``lamp_001`` played on one prim, and those of
        ``c|d`` and ``d`` on another, which stopped the export."""
        from pxr import Usd

        above = self._empty("a|b")
        starts = {"lamp.001": 5, "lamp_001": 25, "c|d": 45, "d": 65}
        for name, start in starts.items():
            RenderEffects.create(objects=[self._cube(name, above)], mode="attribute")
            RenderEffects.key_fade([bpy.data.objects[name]], start=start, end=start + 10, direction="in")
        bpy.context.scene.frame_end = 80
        stage = Usd.Stage.Open(self._write(kind="usd"))
        shown = {}
        for prim in stage.Traverse():
            name, switch = prim.GetAttribute("userProperties:blender:object_name").Get(), prim.GetAttribute("visibility")
            if name in starts:
                self.assertTrue(switch.GetTimeSamples(), name)
                shown[name] = min(t for t in switch.GetTimeSamples() if switch.Get(t) == "inherited")
        self.assertEqual(sorted(starts, key=starts.get), sorted(shown, key=shown.get), shown)
        self.assertEqual(len(set(shown.values())), 4, shown)

    def test_a_record_the_scene_stores_points_too(self):
        """Bug (2026-12-28): what no producer of this write made, a bake's record of before
        or an import's, had no id, and the log said nothing."""
        self._cube("bolt", self._empty("RoomA"))
        self._cube("nut", x=3.0)
        lit = {"map": "a.exr", "scaleOffset": [1, 1, 0, 0]}
        entries = [{"name": "bolt", **lit, "hierarchy": ["RoomA", "bolt"]}, {"name": "nut", **lit, "hierarchy": ["nut"]}]
        SR.LIGHTMAPS.save(DataNodes, SR.LIGHTMAPS.make({"objects": entries}).payload)
        stored = SR.LIGHTMAPS.read_text(DataNodes)
        for kind in ("fbx", "usd", "glb"):
            with self.subTest(kind):
                found = self._pointed(self._write(kind=kind))
                self.assertEqual([found["lightmaps", "name", name] for name in ("bolt", "nut")], ["bolt", "nut"])
        self.assertEqual(SR.LIGHTMAPS.read_text(DataNodes), stored)

    def test_a_usd_of_no_delivery_holds_nothing_of_it(self):
        """A bridge's, or a person's own. Bug (2026-12-28): each prim the write added kept a
        mark in its ``customData``."""
        self._hang(self._cube("Door"), self._rig("Rig", "Base", "Door"), "Door")
        for name, options in (("a.usda", {}), ("b.usda", {"single_root": True}), ("c.usdz", {"single_root": True})):
            with self.subTest(name):
                path = UsdUtils.export(os.path.join(self.root, name), selection_only=False, **options)
                from pxr import Usd

                self.assertNotIn("data_export", Usd.Stage.Open(path).Flatten().ExportToString())

    def test_nothing_of_a_path_is_stored_or_told(self):
        self._fade(self._cube("fan"))
        self._group(self._empty("RoomA"))
        snapshot = FbxUtils.publish(ptk.ExportContext())
        self.assertIn('"name_path"', snapshot.written["lods"], "what the file's writer is given")
        self.assertNotIn("_path", json.dumps(snapshot.record(SR.LODS)))


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    report_suite(__name__)
