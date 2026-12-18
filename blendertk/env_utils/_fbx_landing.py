# !/usr/bin/python
# coding=utf-8
"""What an importer made of an FBX, stood and played as the file says.

Blender's importer reads an FBX's meshes, skins, shapes and materials well and
its nodes in part: a pivot or a rotation of the file's own, the scale a joint
sets aside, a tangent, a step, a joint that slides. It is written in C++, so no
part of it can be corrected from here. So :meth:`blendertk.FbxUtils.import_fbx`
has it read a copy of the file that says none of that (``ptk.FbxMedia.plain_copy``),
and :class:`_FbxLanding` lands what it made from the file itself (``ptk.FbxNodes``)
by the rules every format's objects land by
(:class:`blendertk.env_utils._node_landing._NodeLanding`).
"""

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils._node_landing import _NodeLanding
from blendertk.mat_utils._mat_utils import MatUtils


class _FbxLanding(_NodeLanding):
    """Stands and plays the objects an import created, from the file's own nodes."""

    WEIGHT = ("DeformPercent", 0.01)

    def __init__(
        self,
        nodes: Any,
        created: Iterable[Any],
        *,
        root_skeleton: Optional[int] = None,
        **landing: Any,
    ):
        """
        Parameters:
            nodes: The file's, a ``ptk.FbxNodes``.
            created: The objects the import made of its ``ptk.FbxMedia.plain_copy``.
            root_skeleton: What that copy put the scene's own joints under.
            **landing: :class:`_NodeLanding`'s own.
        """
        objects: Dict[int, Any] = {}
        bones: Dict[int, Tuple[Any, str]] = {}
        mark = ptk.FbxMedia.NODE_ID
        for obj in created:
            uid = self._taken(obj, mark)
            if uid is None and obj.type == "ARMATURE":
                uid = root_skeleton
            if uid is not None:
                objects[uid] = obj
            for bone in obj.pose.bones if obj.type == "ARMATURE" else ():
                uid = self._taken(bone, mark)
                if uid is not None:
                    bones[uid] = (obj, bone.name)
        super().__init__(nodes, objects, bones, **landing)

    # ---------------------------------------------------------------- making
    @staticmethod
    def read(path: str, **options: Any) -> List[Any]:
        """Run Blender's own importer on the FBX at *path*; return the objects it made.

        Raises:
            RuntimeError: This Blender is older than that importer (4.5).
        """
        import bpy

        if "fbx_import" not in dir(bpy.ops.wm):
            raise RuntimeError(f"Importing an FBX needs Blender 4.5 or later; this is {bpy.app.version_string}.")
        before = set(bpy.data.objects)
        # The operator needs a window: driven from a Qt timer, there is none in context.
        with CoreUtils.window_context_override():
            bpy.ops.wm.fbx_import(filepath=path, **options)
        return [obj for obj in bpy.data.objects if obj not in before]

    @classmethod
    def build(
        cls,
        path: str,
        nodes: Any,
        options: Mapping[str, Any],
        *,
        properties: bool = True,
        global_scale: float = 1.0,
        **landing: Any,
    ) -> Tuple[List[Any], "_FbxLanding"]:
        """Make the objects of the FBX at *path*, whose *nodes* these are, the
        scene at the frame rate they are told in.

        A picture that is in the cloud alone is named and not opened, for a read
        downloads it and an import needs only its path: the importer gets an empty
        file of its name, and the image its own path after.

        Parameters:
            path: The FBX.
            nodes: Its ``ptk.FbxNodes``.
            options: Blender's importer's own.
            properties: Keep the properties a person gave the nodes.
            global_scale: The import's own scale.
            **landing: The rest of :meth:`__init__`'s.

        Returns:
            The objects made, where the importer left them, and what lands them.

        Raises:
            ValueError: The file is one ``ptk.FbxMedia.plain_copy`` cannot copy.
        """
        created, root_skeleton = cls._imported(path, options, properties, global_scale)
        cls.keep_time(nodes.fps, nodes.own_fps, landing.get("logger"))
        return created, cls(nodes, created, root_skeleton=root_skeleton, global_scale=global_scale, **landing)

    @classmethod
    def _imported(
        cls, path: str, options: Mapping[str, Any], properties: bool, global_scale: float
    ) -> Tuple[List[Any], Optional[int]]:
        """What Blender's importer makes of a plain copy of the file, and the node that
        copy put the scene's own joints under."""
        import bpy

        named: Dict[str, str] = {}
        with ptk.TempArtifacts("btk_fbx_plain", policy="scoped") as scratch:

            def stand_in(picture: str) -> str:
                if not ptk.FileUtils.is_cloud_placeholder(picture):
                    return picture
                # A folder each: two pictures may share a name.
                here = os.path.join(scratch.dir_path(), os.path.basename(picture))
                open(here, "wb").close()
                named[os.path.normcase(os.path.normpath(here))] = picture
                return here

            copy = ptk.FbxMedia.plain_copy(
                path, scratch.path(extension=".fbx"), file_of=stand_in, properties=properties
            )
            created = cls.read(
                copy["path"], use_anim=False, use_custom_props=True, global_scale=global_scale, **options
            )
            for image in bpy.data.images if named else ():
                picture = named.get(os.path.normcase(os.path.normpath(bpy.path.abspath(image.filepath))))
                if picture:
                    image.filepath = picture
        return created, copy["root_skeleton"]

    @staticmethod
    def _taken(held: Any, mark: str) -> Optional[int]:
        """The node id *held* was marked with, the mark removed."""
        uid = held.get(mark)
        if uid is None:
            return None
        del held[mark]
        return int(uid)

    # -------------------------------------------------------------- at rest
    def stand(self, takes: Iterable[str] = ()) -> None:
        super().stand(takes)
        self._stand_opacity()

    def _stand_data(self, uid: int, obj: Any) -> None:
        attribute = self.nodes.nodes[uid].attribute
        if obj.type == "LIGHT":
            obj.data.use_shadow = bool(attribute.get("CastShadows", True))
        if obj.type == "CAMERA" and obj.data.type == "ORTHO":
            # The file counts the view in widths of 30 of its units, across the picture.
            obj.data.ortho_scale = attribute.get("OrthoZoom", 1.0) * ptk.FbxWriter.ZOOM_WIDTH * self.unit
            obj.data.sensor_fit = "HORIZONTAL"

    def _stand_opacity(self) -> None:
        """Give each plain material the opacity the file states it has, where no
        picture does: the importer reads a Lambert, Phong or Blinn's as solid, and
        what Blender's own writer states of one by another rule."""
        for uid, node in self.nodes.nodes.items():
            slots = getattr(self.objects.get(uid), "material_slots", ())
            for slot, material in zip(slots, node.material_ids):
                opacity = self.nodes.opacities.get(material)
                shader = MatUtils._principled_node(slot.material) if slot.material and opacity is not None else None
                if shader is not None and not shader.inputs["Alpha"].is_linked:
                    shader.inputs["Alpha"].default_value = opacity

    # ------------------------------------------------------------------ shapes
    def play(self, takes: Iterable[str]) -> None:
        if not self.shapes:
            self.shapes = self._blocks()
        super().play(takes)

    def _meshes(self, geometry: int) -> Iterable[Any]:
        """The shape keys of each mesh made of the file's *geometry*, once each."""
        seen = set()
        for uid, node in self.nodes.nodes.items():
            obj = self.objects.get(uid) if node.geometry_id == geometry else None
            keys = getattr(getattr(obj, "data", None), "shape_keys", None)
            if keys is not None and keys not in seen:
                seen.add(keys)
                yield keys

    def _blocks(self) -> Dict[int, List[Tuple[Any, None]]]:
        """``{shape channel: its key blocks}``: by name, a repeated name by its turn."""
        found: Dict[int, List[Tuple[Any, None]]] = {}
        by_mesh: Dict[int, List[int]] = {}
        for uid, shape in self.nodes.shapes.items():
            by_mesh.setdefault(shape.geometry_id, []).append(uid)
        for geometry, channels in by_mesh.items():
            for keys in self._meshes(geometry):
                free = list(keys.key_blocks)[1:]
                for uid in channels:
                    name = self.nodes.shapes[uid].name
                    block = next((b for b in free if CoreUtils.strip_dup_suffix(b.name) == name or b.name == name), None)
                    if block is None and len(channels) == len(keys.key_blocks) - 1:
                        block = keys.key_blocks[1 + channels.index(uid)]
                    if block is not None:
                        free = [b for b in free if b != block]
                        found.setdefault(uid, []).append((block, None))
        return found
