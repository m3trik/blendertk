# !/usr/bin/python
# coding=utf-8
"""How what arrived is shown: a document's ``transforms``, ``curves`` and ``visibility`` sections.

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, List, Optional

import pythontk as ptk

from blendertk.env_utils.maya_bridge._landed_names import _LandedNames
from blendertk.node_utils._node_utils import NodeUtils


class _LookLanding:
    """Gives each Empty its Maya node type and its curve's reach, and hides what the sender's screen did not show."""

    #: What an Empty draws a control's ``look`` as; a control of any other shape is a ball.
    LOOKS = {"cube": "CUBE", "circle": "CIRCLE"}

    def __init__(self, logger: Any) -> None:
        self.logger = logger

    @staticmethod
    def tag(manifest: Any, imported: List[Any], names: Optional[_LandedNames] = None) -> int:
        """Stamp ``maya_node_type`` custom props from the manifest's ``transforms``
        and give each Empty its Maya node type's LOOK.

        Maya groups (shapeless transforms) and locators arrive as look-alike
        Empties; the section says which was which. The custom property persists in
        the .blend, so the way back writes each one as the CORRECT Maya node type
        instead of guessing from its children, and blendertk reads it as the node
        type (``NodeUtils.get_maya_node_type``). The stamp and the look come from
        ``NodeUtils.set_maya_node_type``: a ``group`` is shrunk to Maya's invisible
        group transform instead of a full-size axes cross; a ``locator`` keeps the
        Empty's display, since Maya draws those. Returns the number of Empties tagged.

        Each Empty is the node *names* says it was made of (:class:`_LandedNames`;
        by default the node of its own name).
        """
        types = ptk.HandoffManifest.of(manifest).get(ptk.HandoffManifest.TRANSFORMS)
        if not types:
            return 0
        names = names or _LandedNames.as_named(imported)
        tagged = 0
        for obj in imported:
            if getattr(obj, "type", None) != "EMPTY":
                continue
            node_type = types.get(names.told(obj))
            if node_type:
                tagged += len(NodeUtils.set_maya_node_type(obj, str(node_type)))
        return tagged

    @classmethod
    def draw(
        cls, manifest: Any, imported: List[Any], own_scene: bool = False, names: Optional[_LandedNames] = None
    ) -> int:
        """Draw each Empty a Maya curve transform landed as (a rig's control) at
        its shape's reach: the manifest's ``curves``.

        A transform arrives as an Empty 1 cm across, too small to see or pick. Each is drawn
        at that reach in its own space, as the cube or the ring it is in Maya
        (:attr:`LOOKS`, which show how it is turned), else as a ball, and stays an
        Empty: what reads it (the rig, the way back to Maya) finds it as it was.

        A scene the conversion fills (*own_scene*) moves things along their own
        axes: Blender's default is the world's, under which a control turned with
        its hose looked as if it were not. Returns the number of Empties drawn.
        """
        import bpy

        curves = ptk.HandoffManifest.of(manifest).get(ptk.HandoffManifest.CURVES)
        if not curves:
            return 0
        names = names or _LandedNames.as_named(imported)
        drawn = 0
        for obj in imported:
            if getattr(obj, "type", None) != "EMPTY":
                continue
            entry = curves.get(names.told(obj))
            size = (entry or {}).get("size") if isinstance(entry, Mapping) else None
            if not size or size <= 0:
                continue
            obj.empty_display_type = cls.LOOKS.get(entry.get("look"), "SPHERE")
            obj.empty_display_size = float(size)
            drawn += 1
        if drawn and own_scene:
            bpy.context.scene.transform_orientation_slots[0].type = "LOCAL"
        return drawn

    def hide(self, manifest: Any, imported: List[Any], names: Optional[_LandedNames] = None) -> None:
        """Hide each object the manifest's ``visibility`` section states a plain 0
        for: one Maya's screen does not show for another reason than its own switch (a
        display layer, a drawing override, a shape hidden by itself), which lands with it.

        Best-effort: what it skips is named in one warning. A name is the object
        *names* says its node landed as (:class:`_LandedNames`; by default the object
        of that name)."""
        manifest = ptk.HandoffManifest.of(manifest)
        stated = manifest.get(ptk.HandoffManifest.VISIBILITY) or {}
        off = [name for name, state in stated.items() if state == 0]
        if not off:
            return
        names = names or _LandedNames.as_named(imported)
        landed = {obj.name: obj for obj in imported}
        found = {name: landed.get(names.resolve(name) or "") for name in off}
        hidden = 0
        for obj in filter(None, found.values()):
            obj.hide_viewport = obj.hide_render = True
            hidden += 1
        if hidden:
            self.logger.info(f"Hid {ptk.StrUtils.counted(hidden, 'object')} the sender's screen does not show.")
        skipped = [f"{name} (no imported object matches)" for name in off if found[name] is None]
        if skipped:
            self.logger.warning(
                "Visibility not replayed for "
                f"{ptk.StrUtils.counted(len(skipped), 'object')}: "
                f"{ptk.StrUtils.listed(skipped)}."
            )
