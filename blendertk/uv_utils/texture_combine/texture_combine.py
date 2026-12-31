# !/usr/bin/python
# coding=utf-8
"""Several materials into ONE: one atlas, one material, in place -- no duplicated meshes.

Blender twin of :mod:`mayatk.uv_utils.texture_combine.texture_combine` (name +
behavior). The combine itself -- what is gathered, planned, packed, written,
transferred, recorded, restored and re-combined, and in what order -- is
host-free and lives once in pythontk (:class:`pythontk.TextureCombineBase`),
shared with mayatk's twin. :class:`TextureCombine` runs it on Blender's file through
:class:`~blendertk.uv_utils.texture_combine._combine_host.BlenderCombineHost`,
and adds what the Texture Combine panel asks of the selection.

In Blender's terms:

- The meshes are objects' names; linked duplicates collapse to one mesh
  datablock, and every object using it still receives the result.
- The texture UV map is the one the materials' Image Texture nodes sample
  (:meth:`TextureTransfer.auto_source_uv_set`).
- ``xatlas``, the packer, is provisioned into Blender's Python on first use
  (:meth:`CoreUtils.ensure_packages`), so both DCCs pack identically.
- The material slots a combine empties are removed (an FBX ships every slot an
  object carries), and a source material keeps a fake user while the combine is
  recorded: a .blend drops orphans on save, and :meth:`TextureCombine.restore`
  needs it back.
- The record is :attr:`BlenderCombineHost.SETS`, on the file's private data node
  (never exported); ``ptk.SceneRecords.TEXTURE_COMBINE`` holds what an earlier
  version recorded.
"""

from typing import Dict, List

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.uv_utils.texture_combine._combine_host import BlenderCombineHost
from blendertk.uv_utils.texture_combine._transfer_host import BlenderTransferHost


class TextureCombine(ptk.TextureCombineBase):
    """Combine the selected meshes' materials into one atlas and one material
    (:class:`pythontk.TextureCombineBase`, on Blender's file). Mirror of
    :class:`mayatk.TextureCombine`."""

    HOST = BlenderCombineHost()
    #: What the scene's store keeps for this tool (``ptk.SceneStoreBase.OWNERS``).
    RECORDS = (HOST.SETS, HOST.WRITTEN, HOST.DRAWN)

    def run_transfer(self, **options) -> "ptk.TransferResult":
        """The panel's Transfer mode: UVs OR textures from the selection's
        source onto its targets, one undo step.

        :meth:`pythontk.TransferRun.run` -- its keywords (the panel's rows as
        plain values) and its :class:`pythontk.TransferResult` -- over this
        host (``BlenderTransferHost``; a blank Output Name is :meth:`default_name`'s).
        Mirror of mayatk's.
        """
        return ptk.TransferRun(BlenderTransferHost(combine=self)).run(**options)

    # ------------------------------------------------------------ selection
    # Mirror of mayatk's: what the shared Texture Combine panel sets and reads
    # beside the combine. A face component is ``<object>.f[a:b]`` (mayatk's
    # spelling); Blender selects faces in Edit Mode.

    @classmethod
    def select(cls, nodes) -> int:
        """Replace the selection with *nodes* -- objects (or their names)
        and/or face components (``<object>.f[a:b]``) -- mirror of mayatk's.
        Objects go through ``CoreUtils.select``; face components put their
        objects in Edit Mode with exactly those faces selected. With nothing
        that exists, the selection stays as it is.

        Returns:
            How many of *nodes* were selected: objects the view layer took (a
            hidden or select-disabled one takes none), or face components
            whose object went into Edit Mode.
        """
        import bpy

        objects, faces, components = [], {}, []
        for node in ptk.make_iterable(nodes):
            if isinstance(node, str) and ".f[" in node:
                name, ids = cls.HOST._face_component(node)
                faces.setdefault(name, []).extend(ids)
                components.append(name)
                continue
            obj = bpy.data.objects.get(node) if isinstance(node, str) else node
            if obj is not None:
                objects.append(obj)
        if components:
            edited = cls._select_faces(faces)
            return sum(1 for name in components if name in edited)
        return len(CoreUtils.select(objects)) if objects else 0

    @staticmethod
    def _select_faces(faces: Dict[str, List[int]]) -> set:
        """Edit Mode on the objects of *faces* (``{object name: face ids}``)
        with exactly those faces selected; the names of the objects it put
        there."""
        import bmesh
        import bpy

        objs = [bpy.data.objects[n] for n in faces if n in bpy.data.objects]
        if not objs:
            return set()
        with CoreUtils.window_context_override():
            active = bpy.context.view_layer.objects.active
            if active is not None and active.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            objs = CoreUtils.select(objs)  # the first one active
            if not objs:
                return set()
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.context.tool_settings.mesh_select_mode = (False, False, True)
            for obj in objs:
                bm = bmesh.from_edit_mesh(obj.data)
                bm.faces.ensure_lookup_table()
                wanted = set(faces[obj.name])
                for face in bm.faces:
                    face.select_set(face.index in wanted)
                bm.select_flush_mode()
                bmesh.update_edit_mesh(obj.data)
        return {o.name for o in objs}

    @classmethod
    def selected_faces(cls) -> List[str]:
        """The faces selected in Edit Mode, as ``<object>.f[a:b]`` strings, for
        an island override row -- mirror of mayatk's (Blender has no component
        selection outside Edit Mode, so an Object Mode selection holds none)."""
        import bmesh

        faces: List[str] = []
        for obj in CoreUtils.selected_objects():
            if obj.type != "MESH" or obj.mode != "EDIT":
                continue
            bm = bmesh.from_edit_mesh(obj.data)
            faces += cls._face_ranges(obj.name, [f.index for f in bm.faces if f.select])
        return faces
