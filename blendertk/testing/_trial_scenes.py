# !/usr/bin/python
# coding=utf-8
"""How each awkward scene of Blender is made."""

from contextlib import contextmanager
from typing import Any, Iterator, List, Mapping, Sequence

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class BlenderTrialScenes:
    """Makes the scenes of ``BlenderTrialHost``, in a Blender that holds no work of a person's."""

    #: The scene made last in this Blender (its ``session_uid``): to start over in it takes no new file.
    _last = 0
    #: What a file of its own keeps from scene to scene: the window's.
    _KEPT = {"SCENE", "SCREEN", "WORKSPACE", "WINDOWMANAGER", "BRUSH"}

    def __init__(self) -> None:
        self._running = False

    @contextmanager
    def session(self) -> Iterator[None]:
        import bpy

        self._refuse_to_lose_work()
        held = bpy.context.preferences.edit.use_global_undo
        self._running = True
        try:
            yield
        finally:
            self._running = False
            bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
            bpy.context.preferences.edit.use_global_undo = held

    def holds_work(self) -> bool:
        """Whether a person's work would be lost. One of these scenes is a person's too, from when a run
        ends or :meth:`Trial.scene` hands it over: they may have worked in it."""
        import bpy

        if bpy.app.background or self._running and self._is_own():
            return False
        return bool(bpy.data.filepath or bpy.data.is_dirty)

    def _is_own(self) -> bool:
        import bpy

        return bpy.context.scene.session_uid == BlenderTrialScenes._last

    def _refuse_to_lose_work(self) -> None:
        if self.holds_work():
            raise RuntimeError(
                "A trial starts new scenes, and this one holds work. Save it and start a new file, or run "
                "the trial in a Blender of its own (blender --background)."
            )

    def _start(self) -> Any:
        """A new file, or in one of ours a new scene and nothing else, which takes a hundredth as long."""
        import bpy

        self._refuse_to_lose_work()
        if not self._is_own():
            bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
            if bpy.app.background:  # an undo reads every one again: a quarter of the time without
                window = bpy.context.window
                unused = [*bpy.data.workspaces, *bpy.data.screens]
                bpy.data.batch_remove([b for b in unused if b not in (window.workspace, window.screen)])
        elif bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        old = list(bpy.data.scenes)
        bpy.context.window.scene = stage = bpy.data.scenes.new("trial")
        bpy.data.batch_remove([b for b in CoreUtils.all_ids() if b in old or b.id_type not in self._KEPT])
        bpy.context.preferences.edit.use_global_undo = True
        BlenderTrialScenes._last = stage.session_uid
        return stage

    @CoreUtils.window_context_override()
    def build(self, scene: Mapping[str, str]) -> List[str]:
        import bpy

        stage = self._start()
        stage.unit_settings.scale_length = {"m": 1.0, "cm": 0.01}[scene["unit"]]
        self._per = 1.0 / stage.unit_settings.scale_length
        self._link(self._mesh("bystander"), (20, 0, 0))
        box = self._link(self._mesh("box", scene["mesh"]), (3, 1, 2))
        for i in range(1 if scene["shading"] == "one" else 2):
            box.data.materials.append(bpy.data.materials.new(f"paint{i}"))
            for face in box.data.polygons[10 * i :]:
                face.material_index = i
        box.rotation_euler = (0.17, 0.35, 0)
        self._own(box, scene["own"])
        if scene["parent"] != "none":
            box.parent = self._link(None, (0, 0, 0), "grp")
            if scene["parent"] == "uneven group":
                box.parent.rotation_euler.z = 0.5
                box.parent.scale = (2, 1, 1)
        if scene["data"] == "instance":
            twin = self._link(box.data, (-9, 0, 0), "twin")
            twin.rotation_euler = box.rotation_euler
        self._deform(box, scene["history"], bpy.context.view_layer)
        if scene["child"] != "none":
            kid = self._mesh("kid") if scene["child"] == "mesh" else None
            self._link(kid, (5, 3, 2), "kid").parent = box
        if scene["name"] == "digits":  # as Blender numbers a second object of a name
            box.name = "box.001"
            self._link(self._mesh("box"), (-5, 0, 8), "box")
        self._hold(box, scene["held"])
        if scene.get("motion") == "NLA":
            self._key(box, 2, 4)
            motion = box.animation_data
            motion.nla_tracks.new().strips.new("strip", 1, motion.action)
            motion.action = None
        elif scene.get("motion") == "IK switch":
            self._ride(box, bpy.context.view_layer)
        given = [box]
        if scene["count"] == "two":
            given.append(self._link(self._mesh("more"), (0, 0, 12)))
        if scene.get("file") == "linked library":
            given[0] = box = self._as_linked(box)
        stage.frame_set(int(scene["time"]))  # before it is hidden: Blender moves nothing it does not show
        self._show(box, scene["shown"], bpy.context.view_layer)
        names = self._given(given, scene.get("given", ""))
        stage.tool_settings.use_keyframe_insert_auto = scene["autokey"] == "on"
        bpy.context.view_layer.update()
        CoreUtils.undo_push("trial scene")
        return names

    def _link(self, data: Any, at: Sequence[float], name: str = "") -> Any:
        import bpy

        obj = bpy.data.objects.new(name or data.name, data)
        obj.location = [v * self._per for v in at]
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def _mesh(self, name: str, kind: str = "cube") -> Any:
        import bmesh
        import bpy
        from mathutils import Matrix

        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bm.loops.layers.uv.new("UVMap")
        size = Matrix.Diagonal((2 * self._per, self._per, 3 * self._per, 1))
        bmesh.ops.create_cube(bm, size=1, matrix=size, calc_uvs=True)
        if name == "box":
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=59 if kind == "dense" else 2, use_grid_fill=True)
        if kind == "ngon and hole":
            bm.faces.ensure_lookup_table()
            bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES")
            flat = next(e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle() < 0.01)
            bmesh.ops.dissolve_edges(bm, edges=[flat])
        elif kind == "degenerate":
            # An edge of no length and a face of no area, on a cube still flat: the vertices slide in the
            # planes they lie in (a face bent out of its plane is a condition of its own).
            for vert in bm.verts:
                x, y, z = vert.co / self._per
                if -0.5 < x < 0 and y < 0 and z > 1.4:
                    vert.co.x = -vert.co.x
        bm.to_mesh(mesh)
        bm.free()
        if kind == "locked normals":
            sharp = mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
            sharp.data.foreach_set("value", [True] * len(mesh.edges))
            mesh.normals_split_custom_set([(0, 1, 0) if c.vertex_index < 4 else (0, 0, 0) for c in mesh.loops])
        elif kind == "no uvs":
            mesh.uv_layers.remove(mesh.uv_layers[0])
        elif kind == "two uv sets":
            mesh.uv_layers.new(name="lightmap")
            mesh.color_attributes.new("Color", "BYTE_COLOR", "CORNER")
        return mesh

    def _own(self, box: Any, kind: str) -> None:
        import bpy
        from mathutils import Matrix, Vector

        bpy.context.view_layer.update()
        if kind == "mirrored":
            box.scale.x = -1
        elif kind == "uneven":
            box.scale = (1, 2, 0.5)
        elif kind == "pivot off":
            to = box.matrix_world.inverted() @ Vector((6 * self._per, 0, 0))
            box.data.transform(Matrix.Translation(-to))
            box.location = (6 * self._per, 0, 0)
        elif kind == "frozen":
            box.data.transform(box.matrix_world)
            box.matrix_world = Matrix()

    def _deform(self, box: Any, kind: str, layer: Any) -> None:
        import bpy
        from mathutils import Vector

        if kind == "live":  # one that leaves the shape alone, so a tool's result should not change
            box.modifiers.new("Triangulate", "TRIANGULATE").keep_custom_normals = True
        elif kind == "skin":
            rig = self._link(bpy.data.armatures.new("rig"), (3, 1, 0))
            layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for i in (0, 1):
                bone = rig.data.edit_bones.new(f"bone{i}")
                bone.head, bone.tail = (0, 0, 2 * i * self._per), (0, 0, (2 * i + 2) * self._per)
            bpy.ops.object.mode_set(mode="OBJECT")
            layer.objects.active = None
            half = len(box.data.vertices) // 2
            for i, part in enumerate((range(half), range(half, 2 * half))):
                box.vertex_groups.new(name=f"bone{i}").add(list(part), 1.0, "REPLACE")
            box.modifiers.new("Armature", "ARMATURE").object = rig
        elif kind == "blend shape":
            box.shape_key_add(name="Basis")
            key = box.shape_key_add(name="up")
            for point in key.data[:5]:
                point.co += Vector((0.2, 0, 0.3)) * self._per
            key.value = 0.5

    def _key(self, box: Any, channel: int, by: float) -> None:
        start = box.location[channel]
        for frame, at in ((1, 0), (10, by)):
            box.location[channel] = start + at * self._per
            box.keyframe_insert("location", index=channel, frame=frame)

    def _hold(self, box: Any, kind: str) -> None:
        import bpy

        if kind == "locked":
            box.lock_location = (True, True, True)
            box.lock_rotation[0] = True
        elif kind == "keyed":
            self._key(box, 0, 5)
            self._shared(box)
        elif kind == "turning":
            for frame, turn in ((1, 0), (10, 0.9)):
                box.rotation_euler.z = turn
                box.keyframe_insert("rotation_euler", index=2, frame=frame)
            self._shared(box)
        elif kind == "constrained":  # to where it stands already: what is written to its location shows nowhere
            holder = self._link(None, (0, 0, 0), "holder")
            bpy.context.view_layer.update()
            holder.location = box.matrix_world.translation
            box.constraints.new("COPY_LOCATION").target = holder

    def _shared(self, box: Any) -> None:
        """Another object, that no tool is given, plays the keys of the box."""
        played = self._link(None, (0, 20, 0), "fellow").animation_data_create()
        played.action = box.animation_data.action
        played.action_slot = box.animation_data.action_slot

    def _ride(self, box: Any, layer: Any) -> None:
        """The box on the end of a leg that plants its foot, and swings from the hip from frame 4 to 7 on."""
        import bpy

        rig, foot = self._link(bpy.data.armatures.new("leg"), (0, 0, 0)), self._link(None, (0, 0, 0), "foot")
        layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        joints, last = ((0, 0, 4), (0, 1, 2), (0, 0, 0)), None
        for i in (0, 1):
            bone = rig.data.edit_bones.new(f"leg{i}")
            bone.head, bone.tail = ([v * self._per for v in at] for at in joints[i : i + 2])
            bone.parent, last = last, bone
        bpy.ops.object.mode_set(mode="OBJECT")
        layer.objects.active = None
        hip, shin = rig.pose.bones
        hip.rotation_mode = "XYZ"
        plant = shin.constraints.new("IK")
        plant.target, plant.chain_count = foot, 2
        self._key(foot, 1, 2)
        turn = (hip, "rotation_euler", ((1, (0, 0, 0)), (10, (0.7, 0, 0))))
        for owner, path, rows in (turn, (plant, "influence", ((4, 1), (7, 0)))):
            for frame, value in rows:
                setattr(owner, path, value)
                owner.keyframe_insert(path, frame=frame)
        bpy.context.scene.frame_set(1)
        hold = box.constraints.new("CHILD_OF")
        hold.target, hold.subtarget = rig, shin.name
        hold.inverse_matrix = (rig.matrix_world @ shin.matrix).inverted()

    @staticmethod
    def _show(box: Any, kind: str, layer: Any) -> None:
        import bpy

        if kind == "hidden":
            box.hide_set(True, view_layer=layer)
        elif kind == "hidden in the viewport":
            box.hide_viewport = True
        elif kind in ("layer", "excluded collection"):  # Maya's reference layer: shown, never picked
            top = bpy.context.scene.collection
            home = bpy.data.collections.new("layer")
            top.children.link(home)
            home.objects.link(box)
            top.objects.unlink(box)
            home.hide_select = kind == "layer"
            layer.layer_collection.children["layer"].exclude = kind != "layer"

    @staticmethod
    def _as_linked(box: Any) -> Any:
        """The scene's box in a file of its own, linked here in its place."""
        import bpy

        path = ptk.TempArtifacts("blendertk_trial", policy="session").path(extension=".blend")
        name = box.name
        bpy.data.libraries.write(path, {box})
        bpy.data.objects.remove(box)
        with bpy.data.libraries.load(path, link=True) as (_, wanted):
            wanted.objects = [name]
        bpy.context.scene.collection.objects.link(wanted.objects[0])
        return wanted.objects[0]

    def _given(self, objects: List[Any], kind: str) -> List[str]:
        import bpy

        box = objects[0]
        if kind == "nothing":
            return []
        if kind == "a name that is gone":
            return ["gone"]
        if kind == "a group":
            box.parent = self._link(None, (0, 0, 0), "grp")
            return ["grp"]
        if kind == "a camera too":
            objects = [box, self._link(bpy.data.cameras.new("camera"), (0, -9, 3))]
        elif kind == "edit mode":  # with some faces picked: how Blender takes faces
            for face in box.data.polygons:
                face.select = face.index < 4
            CoreUtils.select([box])
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_mode(type="FACE")
        return [obj.name for obj in objects]
