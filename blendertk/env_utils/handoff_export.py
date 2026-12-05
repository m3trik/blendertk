# !/usr/bin/python
# coding=utf-8
"""Blender-side selection + export hooks shared by the hand-off bridge engines.

:class:`BlenderExportMixin` supplies the two DCC-specific :class:`pythontk.HandoffBridge`
hooks every Blender-originating bridge shares -- read the selection and export it in
the request's carrier, FBX (including the strip-materials path) or USD -- so the Maya
bridge, the Unity bridge, and any future Blender->X bridge don't each re-implement
them. Mirror of mayatk's :class:`mayatk.env_utils.handoff_export.MayaExportMixin`.

:class:`BridgeHost` is the host half of tentacle's shared bridge panels
(``btk.BridgeHost``; mirror of mayatk's): a Scope's objects, what a send of them
ships, and where an optional package installs.

``import bpy`` is deferred into the strip path so the engine surface resolves under
headless ``blender --background`` and outside Blender entirely; ``blendertk`` itself
imports Qt-free.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

import blendertk as btk
import pythontk as ptk
from pythontk import Payload


class BlenderExportMixin:
    """The Blender producer hooks for hand-off bridges (``_resolve_objects`` + ``_produce``).

    Supplies the two DCC-specific :class:`pythontk.HandoffBridge` steps every
    Blender-originating bridge shares -- read the selection and produce the
    :class:`pythontk.Payload` in the request's carrier (FBX, incl. the
    strip-materials path, or USD). Bridges needing side artifacts override
    :meth:`_produce` and call :meth:`_export_payload` themselves with a path whose
    extension names the carrier. Mirror of mayatk's
    :class:`mayatk.env_utils.handoff_export.MayaExportMixin`.
    """

    #: Ship the shared ``data_export`` carrier alongside the exported objects.
    #:
    #: ``data_export`` is the in-band metadata surface -- the lightmap manifest and
    #: every future producer stamp custom properties onto that one Empty, and the FBX
    #: exporter carries them as user properties. A *selection* export omits it (it is
    #: not in the selected set nor its hierarchy closure), so a bridge whose consumer
    #: READS that metadata must opt in or its deliverable silently arrives bare. Off
    #: by default: to a bridge that only wants geometry the carrier is a stray empty
    #: in the target's outliner. Mirror of mayatk's flag of the same name.
    #:
    #: Turning it on also forces the export options the carrier needs to mean anything
    #: (``use_custom_props``, ``EMPTY`` in ``object_types``) -- see :meth:`_export_fbx`.
    include_data_export: bool = False

    #: ``FbxUtils.STAGERS`` names this bridge's write runs (mirror of mayatk's
    #: ``export_stagers``).  A stager mutates the scene for the write and undoes
    #: it after; it produces no record.  A bridge whose consumer READS the
    #: curve-proxy transport (the Unity importers rebind it) names
    #: ``"render_effects"``: each keyed channel, and each emissive-group
    #: copy's weight, is staged as one proxy Empty, which the write ships
    #: beside the object it hangs under.  Not the default: a bake or DCC hand-off has no
    #: consumer for a ``<node>__opacity`` child and would ship it as a stray
    #: Empty.  Which RECORDS a hand-off refreshes is
    #: not a bridge decision: the write runs with a HANDOFF context, which
    #: refreshes exactly the ``ptk.SceneRecords.Kind.DERIVED`` records (the visibility tracks
    #: read the curves themselves, which an artist edits between one push and
    #: the next) and leaves the authored ones alone -- a producer with nothing
    #: to publish clears its record, and a bridge that merely ships the carrier
    #: is not the authority on a bake the scene's markers no longer describe.
    export_stagers: Tuple[str, ...] = ()

    #: Leave a rig's apparatus out of the FBX payload -- here its control and
    #: mechanism bones, through the exporter's ``use_armature_deform_only``
    #: (the Scene Exporter's Exclude Rig Helpers row does the same to its own
    #: FBX). A bridge whose consumer plays only the baked motion opts in: the
    #: GLB route. Off by default: a DCC hand-off may rebuild the rig from those
    #: very bones. Mirror of mayatk's flag of the same name.
    drop_rig_apparatus: bool = False

    #: Bake the scene's animation (and split its declared takes) when the
    #: request does not say: the ``INCLUDE_ANIMATION`` param wins whenever it is
    #: given. A bridge whose consumer plays the FBX's animation and whose panel
    #: offers no animation knob opts in (Blender's exporter writes no take at
    #: all unless it bakes). Mirror of mayatk's flag of the same name.
    include_animation: bool = False

    #: Ship the sent lights when the request does not say: the ``INCLUDE_LIGHTS``
    #: param wins whenever it is given. Off by default: an asset hand-off ships
    #: assets, and the far side has its own lights. A DCC hand-off whose sidecar
    #: states each light opts in (``MayaBridge``): the FBX writes the light
    #: objects, the USD its light prims, so each node arrives for its statement.
    include_lights: bool = False

    #: Whether an animated write splits the scene's declared shots into one
    #: FBX take each (:meth:`FbxUtils.apply_takes_from_node`). On where the far
    #: side plays the FBX's takes: the WebXR preview's GLB carries one clip per
    #: take (Unity's sends write through the Scene Exporter, which splits its
    #: own). A DCC hand-off turns it OFF (``MayaBridge``): every importer plays ONE take (Maya's the
    #: last, Blender's the first stack per object), the receiver lands the
    #: shots from the manifest's ``shots`` section, and the split is nothing it
    #: reads. Unsplit, the write is the one scene-range take. Mirror of
    #: mayatk's flag of the same name.
    split_takes: bool = True

    def _export_stagers(self) -> Tuple[str, ...]:
        """:attr:`export_stagers` as a tuple -- the stager names this bridge's
        write runs under (which RECORDS refresh is the context's call, not a
        bridge's; see :attr:`export_stagers`)."""
        return tuple(self.export_stagers)

    def _handoff_context(
        self, objects=None, writer: Optional[str] = "fbx", writer_options=None
    ) -> "ptk.ExportContext":
        """The export context of a send of *objects*: a HANDOFF context (only
        the DERIVED records refresh) scoped to what it ships, as the Scene
        Exporter's is -- so its export-scoped records state what it ships, not
        the whole scene. ``None`` scopes nothing out. *writer* is the carrier
        the send writes, which states the records' unit. Mirror of mayatk's."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        scope = (
            None
            if objects is None
            else tuple(o if isinstance(o, str) else o.name for o in objects)
        )
        return FbxUtils.export_context(
            mode=ptk.ExportContext.HANDOFF,
            writer=writer,
            writer_options=writer_options,
            scope=scope,
        )

    def _includes_animation(self, params: Dict[str, Any]) -> bool:
        """Whether this send carries animation: ``INCLUDE_ANIMATION`` when
        *params* gives it, else :attr:`include_animation`."""
        return bool(params.get("INCLUDE_ANIMATION", self.include_animation))

    def _includes_lights(self, params: Dict[str, Any]) -> bool:
        """Whether this send carries its lights: ``INCLUDE_LIGHTS`` when *params*
        gives it, else :attr:`include_lights`."""
        return bool(params.get("INCLUDE_LIGHTS", self.include_lights))

    def lightmap_search_dirs(self) -> List[str]:
        """Where Blender's map files live now (:class:`pythontk.PreviewBridge` hook).

        Answers the question the FBX's lightmap manifest cannot: it records the
        folder the bake was COMMITTED from, and a project reorganized since (or
        opened on another machine) leaves every EXR lookup missing -- which
        previews as an unlit push and reads as a broken bake. Mirror of
        mayatk's method of the same name: the workspace's texture folders plus
        wherever the markers' maps were actually found
        (:meth:`LightmapRecords.search_dirs`), so a map the walk had to go
        looking for still reaches a consumer that can only join a basename
        against a list.
        """
        from blendertk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        return LightmapRecords.search_dirs()

    def hdr_codec(self) -> Any:
        """What a GLB built here encodes its float images with (:class:`pythontk.PreviewBridge` hook).

        Blender's own image I/O (``LightmapWebExport``: ``encode_hdr_for_web``
        for the lightmaps, ``encode_hdr_radiance`` for the reflection probe).
        The build runs in Blender's Python, which ships no cv2 -- pythontk's
        only float-image codec -- so without it every push of a baked scene
        previewed unlit, each map warned "not encoded" (measured 2026-10-17).
        """
        from blendertk.light_utils.lightmap_baker.web_export import (
            LightmapWebExport,
        )

        return LightmapWebExport

    #: What the USD carrier does with linked duplicates in the export set. USD
    #: leaves Blender FLAT (``use_instancing`` off: USD's instancing hands Maya
    #: read-only prototypes, not its shared-shape model, and prototype prim names
    #: break 1:1 name matching), so data sharing does not survive the hop.
    #: ``False`` (default) REFUSES the send with a pointer at FBX, which carries
    #: instancing natively -- for a scene hand-off a flat copy is a silent
    #: structural loss (what reverted a USD default on 2026-08-02). ``True`` lets
    #: it through flat with a warning: right for a texturing / baking target that
    #: never hands geometry back. Mirror of mayatk's flag of the same name.
    usd_flattens_instances: bool = False

    def _data_export_carrier(
        self, objects=None, writer: Optional[str] = "fbx", writer_options=None
    ) -> List[Any]:
        """``[data_export]`` when this bridge ships it and the scene has one, else ``[]``.

        Never *creates* the carrier: absent means the scene has no in-band metadata to
        ship, and manufacturing an empty one would only put a stray Empty in the
        deliverable. Returned as a list so callers concatenate rather than branch.
        """
        if not self.include_data_export:
            return []
        try:
            from blendertk.node_utils.data_nodes import DataNodes
            from blendertk.env_utils.fbx_utils import FbxUtils
        except ImportError:  # engine-surface tests outside Blender
            return []

        # Make the DERIVED records current first -- and only those: a HANDOFF
        # context refreshes by kind (see :attr:`export_stagers`), so a bridge
        # never clears a record it is not the authority on. Scoped to
        # *objects*, what this send ships, as the Scene Exporter's context
        # is (mirror of mayatk's ``_handoff_context``): its export-scoped
        # records state what it ships, and the bracket around the write puts
        # the scene's own copy back after it.
        try:
            FbxUtils.publish(self._handoff_context(objects, writer, writer_options))
        except Exception:  # noqa: BLE001
            self.logger.debug("data_export refresh skipped.", exc_info=True)

        node = DataNodes.get_export_node(create=False)
        return [node] if node is not None else []

    def _resolve_objects(self, objects):
        """Return the objects to export; ``None`` -> current selection."""
        if objects is None:
            objects = btk.selected_objects()
        return objects or []

    @staticmethod
    def _hierarchy_closure(objects, descend: bool = True) -> List[Any]:
        """*objects* plus their ancestors (and, per *descend*, descendants).

        Blender's FBX exporter writes EXACTLY the given objects -- an unlisted
        parent Empty is dropped and its children re-root, so a bare selection
        silently flattens the scene graph on the far side (live report). Two
        directions, separately load-bearing:

        - **Ancestors** (always) carry the path: only the chain itself is
          added, never an ancestor's other children -- sending one mesh must
          not widen to its siblings.
        - **Descendants** (*descend*) carry the content: selecting a group
          Empty means sending the group (Maya's export-selection includes the
          subtree; Blender's does not, so the closure supplies the parity).
          The Visible Only scope passes ``descend=False`` -- re-adding a
          HIDDEN child of a visible parent would defeat the scope.

        Accepts names or objects; unresolvable names drop (matching
        ``FbxUtils.export``'s tolerance). Outside Blender (engine-surface
        tests) there is no ``bpy`` and nothing to close over -- the input
        passes through unchanged.
        """
        try:
            import bpy
        except ImportError:
            return list(objects)

        resolved: List[Any] = []
        for o in objects:
            obj = bpy.data.objects.get(o) if isinstance(o, str) else o
            if obj is not None and obj not in resolved:
                resolved.append(obj)

        closure = list(resolved)
        seen = set(closure)
        for obj in resolved:
            parent = obj.parent
            while parent is not None and parent not in seen:
                seen.add(parent)
                closure.append(parent)
                parent = parent.parent
            if not descend:
                continue
            for child in obj.children_recursive:
                if child not in seen:
                    seen.add(child)
                    closure.append(child)

        # The private records (``data_internal``) live on the scene, not on an
        # object -- the structural guarantee Maya's network node gives. A file
        # saved before 2026-09-18 still keeps them on a ``data_internal`` Empty
        # until its first private write folds them in, and a whole-scene send
        # would sweep that in (``include_data_export`` forcing
        # ``use_custom_props`` then ships them as FBX user properties).
        from blendertk.node_utils.data_nodes import DataNodes

        return [o for o in closure if o.name != DataNodes.INTERNAL]

    @classmethod
    def scope_closure(
        cls, objects, params: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        """What a send of *objects* under *params*' Scope ships: their hierarchy closure.

        The one rule every Blender bridge exports by -- this mixin's own
        :meth:`_produce`, the texture bridges' produce steps (Marmoset and
        Substance are not export-mixin bridges) and the panels' scope
        resolution (``BridgeHost.scope_closure``) alike. A scoped
        group ships the subtree it names, as Maya's export-selection does,
        except under Visible Only, which must not re-add a hidden child (see
        :meth:`_hierarchy_closure`).

        Parameters:
            objects: Objects or names the scope resolved to.
            params: The send's parameters; only ``SCOPE`` is read (an absent or
                unknown one is Selected, per :meth:`pythontk.HandoffScope.word`).

        Returns:
            The closed object list (*objects* unchanged outside Blender).
        """
        scope = ptk.HandoffScope.word((params or {}).get(ptk.HandoffScope.PARAM))
        return cls._hierarchy_closure(
            objects, descend=scope != ptk.HandoffScope.VISIBLE
        )

    def _scene_objects(self) -> List[Any]:
        """Every object in the CURRENT scene (the whole-scene hand-off).

        Used by ``save_as``, where "save the scene as ..." means the scene rather than
        the selection. The current scene's objects, NOT ``bpy.data.objects`` -- the
        latter also sweeps in unlinked/orphaned objects and objects belonging to other
        scenes (same rule as the panel's "Entire Scene" scope). Unfiltered by type: the
        export's ``object_types`` already decides what travels, and empties/armatures
        must travel.
        """
        import bpy

        return list(bpy.context.scene.objects)

    @staticmethod
    def _visible_objects() -> List[Any]:
        """Every CURRENTLY VISIBLE object in the scene (the Visible Only scope).

        Mirror of mayatk's, and the same sibling relationship to
        :meth:`_scene_objects`: the two widening scopes
        ``uitk.bridge.Parameters.scope_spec`` declares. Static because it
        consults only the scene, which lets
        ``BridgeHost.resolve_scope`` call it for panels
        whose bridge has no export mixin -- one implementation of "visible".

        Unfiltered by type, exactly as ``_scene_objects`` is: a visible group
        Empty is part of what the user sees, and the export's ``object_types``
        already decides what travels. ``visible_get()`` rather than
        ``hide_viewport``: it answers for the evaluated view layer, which is
        what "visible" means to the person looking at the screen.
        """
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        # the layer on screen: the window's (windowless, a bare visible_get reads
        # the scene's default layer)
        vl = CoreUtils._active_view_layer()
        return [o for o in bpy.context.scene.objects if o.visible_get(view_layer=vl)]

    def _produce(self, objects, request) -> Payload:
        """Export the hierarchy closure of *objects* to a temp FBX :class:`pythontk.Payload`.

        The closure (see :meth:`_hierarchy_closure`) happens here, not in
        ``_resolve_objects``, because it is scope-dependent: Visible Only must
        not descend into hidden children, and only the request carries the
        scope. The closed set rides on ``Payload.extras["export_set"]`` so a
        subclass sidecar (e.g. the Maya bridge's manifest) covers exactly what
        was exported -- a group-Empty send must manifest the DESCENDANT
        meshes' materials, not just the selected Empty.
        """
        objects = self.scope_closure(objects, request.params)
        path = self._make_payload_path(self.payload_extension(request))
        self._export_payload(objects, path, request.params)
        return Payload(primary=path, extras={"export_set": objects})

    def _payload_writers(
        self,
    ) -> Dict[str, Callable[[List[Any], str, Dict[str, Any]], None]]:
        """``{carrier: writer(objects, path, params)}`` -- the Strategy table.

        A new carrier is one entry here plus its writer; a bridge that needs a
        different surface for one carrier overrides the entry, not the dispatch.
        Mirror of mayatk's.
        """
        return {"fbx": self._export_fbx, "usd": self._export_usd}

    def _export_payload(
        self, objects: List[Any], path: str, params: Dict[str, Any]
    ) -> None:
        """Export *objects* to *path* in the carrier its extension names -- the
        ONE dispatch, keyed on the extension (:meth:`pythontk.HandoffBridge.carrier_of`)
        so a bridge that builds its own payload path only has to name it right.

        A transient edit (``ShotStore.transient_edit``): the write stages,
        bakes and puts the scene back, so the Shot Sequencer credits none of
        its key edits to a shot -- a Unity send added a non-member keyed in
        the active shot's frames to its members (2026-10-05). Blender's bracket
        (``SequencerHost.transient_edit``) evaluates the scene before it closes:
        Blender reports an edit at the next evaluation, after the bracket."""
        from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import SequencerHost

        with SequencerHost.transient_edit():
            self._payload_writers()[self.carrier_of(path)](objects, path, params)

    def _fbx_options(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Blender ``export_scene.fbx`` options derived from the bridge params.

        Bridges that need a different surface override this.

        ``object_types`` widens ``fbx_utils._EXPORT_DEFAULTS`` for the DCC-to-DCC hand-off:
        Blender's exporter drops every excluded type and re-roots its children, so the set
        must cover everything whose absence is SILENT loss on the far side — ``EMPTY``
        (the scene graph; Maya groups), ``ARMATURE`` (skin deformation — the mirror of
        mayatk's ``FBXExportSkins``), ``OTHER`` (curve / text / metaball geometry, which
        the exporter meshes on the way out). Cameras stay out, and lights unless the
        send carries them (:meth:`_includes_lights`): the hand-off ships assets, and
        the far side has its own.
        """
        types = {"MESH", "EMPTY", "ARMATURE", "OTHER"}
        if self._includes_lights(params):
            types.add("LIGHT")
        return dict(
            object_types=types,
            # Mirror of mayatk's pinned ``FBXExportTangents``: an asset that
            # ships no tangents leaves its tangent basis for the receiver to
            # invent, and receivers disagree — three.js swaps in a screen-space
            # derivative basis and flips green to compensate, while a baker
            # wants the SAME basis the asset was authored against.
            use_tspace=True,
            embed_textures=bool(params.get("EMBED_TEXTURES", True)),
            path_mode=("COPY" if params.get("EMBED_TEXTURES", True) else "AUTO"),
            use_triangles=bool(params.get("TRIANGULATE", False)),
            bake_anim=self._includes_animation(params),
            # One scene-range AnimStack with ABSOLUTE times: the exporter's default
            # multi-stack modes write one start-zeroed stack per action, so a clip
            # keyed at 10-90 arrives in the target at 0-80 (measured on the pull
            # route). Same rule as FbxUtils.export / the Scene Exporter.
            bake_anim_use_nla_strips=False,
            bake_anim_use_all_actions=False,
            apply_unit_scale=bool(params.get("APPLY_UNIT_SCALE", True)),
        )

    def _export_fbx(
        self, objects: List[Any], fbx_path: str, params: Dict[str, Any]
    ) -> None:
        """Export *objects* to *fbx_path* with FBX options derived from *params*.

        When ``INCLUDE_MATERIALS`` is False the objects are copied (full data copy),
        their material slots cleared on the copies, the copies exported, then removed
        -- the originals and the user's selection are untouched (Blender's FBX
        exporter has no "exclude materials" flag). Only what holds material slots
        is copied, and whatever hangs under a copy: the rest -- a camera, an
        Empty -- has nothing to clear, and ships as itself.

        The ``data_export`` carrier (when :attr:`include_data_export`) joins the export
        set but never the strip copy -- it holds no material slots to clear, and a copy
        would ship under a ``.001`` name the consumer does not look for.
        """
        # Inside the export bracket, like the Scene Exporter: the stagers run
        # on entry, and their finish on exit AFTER the file exists (mirror of
        # mayatk: a session stager such as the shadow preview must detach
        # before the write and re-attach after it).
        btk.FbxUtils.begin_export(stagers=self._export_stagers())
        try:
            fbx_opts = self._fbx_options(params)
            # The records labeled with the unit this write gives the file
            # (``apply_unit_scale`` off ships one BU as one meter).
            carrier = self._data_export_carrier(objects, "fbx", fbx_opts)
            # Forced HERE rather than declared in _fbx_options, which subclasses
            # override wholesale: the exporter drops custom properties by default and
            # excluded object types outright, so either omission ships an Empty named
            # `data_export` carrying nothing -- the failure that looks most like
            # success. The shared step the write itself takes too (it coerces a
            # list- or string-shaped `object_types`, which set("MESH") would explode).
            btk.FbxUtils._force_carrier_readability(carrier, fbx_opts)
            if self.drop_rig_apparatus:
                # Forced here for the carrier's reason: _fbx_options is
                # overridden wholesale, and the flag must survive that.
                fbx_opts["use_armature_deform_only"] = True

            # Guards the reset below on having ATTEMPTED the split rather than on
            # having armed one, mirroring mayatk: a raise inside ``apply_takes``
            # would otherwise leave armed state behind with nothing to clear it.
            wants_animation = self._includes_animation(params)
            if wants_animation:
                # Realize the shots the scene DECLARES as named AnimStacks, so an
                # animated hand-off whose far side plays takes carries per-shot
                # clips rather than one whole-timeline take a consumer has to
                # slice by hand. Mirror of
                # ``mtk.MayaExportMixin._export_fbx``: the take split reached only
                # the Scene Exporter, which calls it explicitly, so the preview and
                # the exporter disagreed about whether shots survive.
                #
                # Declared, never regenerated -- this arms whatever is already on the
                # carrier, so a preview push stays free of scene side effects.
                #
                # Only where the far side plays the takes (:attr:`split_takes`): a
                # DCC hand-off ships the one scene-range take, and ``apply_takes``
                # of nothing still clears a split some earlier write left armed
                # (armed takes are consumed by EVERY write until reset).
                takes = (
                    btk.FbxUtils.apply_takes_from_node()
                    if self.split_takes
                    else btk.FbxUtils.apply_takes(())
                )
                if takes:
                    self.logger.info(f"Animation: realized {takes} declared take(s).")

            try:
                if bool(params.get("INCLUDE_MATERIALS", True)):
                    btk.FbxUtils.export_selection_fbx(
                        filepath=fbx_path, objects=list(objects) + carrier, **fbx_opts
                    )
                    return

                # Strip-materials path: export shader-less copies, leave originals alone.
                import bpy

                src = [
                    bpy.data.objects.get(o) if isinstance(o, str) else o
                    for o in objects
                ]
                src = [o for o in src if o is not None]
                # Only what holds material slots is copied -- and whatever hangs
                # under a copy, so the hierarchy below survives the re-parenting.
                # The rest has nothing to clear, and a copy of it would ship under
                # a ``.001`` name: a camera the WebXR preview starts its views at,
                # found by name, would be found by nothing. It ships as itself.
                copied = {
                    o for o in src if hasattr(getattr(o, "data", None), "materials")
                }
                grew = True
                while grew:
                    grew = False
                    for o in src:
                        if o not in copied and o.parent in copied:
                            copied.add(o)
                            grew = True
                kept = [o for o in src if o not in copied]
                dups = []  # (object, copied_data)
                dup_of = {}
                for o in [o for o in src if o in copied]:
                    nd = o.copy()
                    copied_data = None
                    if getattr(o, "data", None) is not None:
                        copied_data = o.data.copy()
                        nd.data = copied_data
                    bpy.context.scene.collection.objects.link(nd)
                    dups.append((nd, copied_data))
                    dup_of[o] = nd
                # Re-parent each copy onto the copy of its parent: ``o.copy()`` keeps
                # ``.parent`` aimed at the ORIGINAL, which is not in the exported set,
                # so the exporter would re-root every child and the strip path would
                # flatten the very hierarchy the closure preserved. The copied
                # ``matrix_parent_inverse`` stays valid -- the new parent has the
                # source parent's transform -- so assigning ``.parent`` directly
                # keeps world placement. A parent that ships as itself keeps its
                # copied children as they are -- it IS in the file. A parent OUTSIDE
                # the set stays aimed at the original (unexported -> the exporter
                # re-roots that child with its world transform, same as before the
                # closure existed).
                for o in dup_of:
                    if o.parent in dup_of:
                        dup_of[o].parent = dup_of[o.parent]
                # A curve proxy the open staging hung under a copied object
                # rides the copy for the write, as Maya's strip copy carries
                # its children: the write ships a staged node only beside its
                # parent, and the original stays out of the file. Unity binds a
                # proxy by its parent's path, so the fade lands on the copy.
                moved = []  # (proxy, original parent)
                try:
                    for node in btk.FbxUtils._staged_nodes():
                        if node.parent in dup_of:
                            moved.append((node, node.parent))
                            node.parent = dup_of[node.parent]
                    for obj, _ in dups:
                        data = getattr(obj, "data", None)
                        if data is not None and hasattr(data, "materials"):
                            data.materials.clear()
                    btk.FbxUtils.export_selection_fbx(
                        filepath=fbx_path,
                        objects=[d[0] for d in dups] + kept + carrier,
                        **fbx_opts,
                    )
                finally:
                    # Back under its original before the copies go: the
                    # bracket's finish removes it, but a proxy re-rooted by a
                    # removed parent would sit at the world origin until then.
                    for node, original in moved:
                        try:
                            node.parent = original
                        except ReferenceError:
                            pass
                    for obj, copied_data in dups:
                        try:
                            bpy.data.objects.remove(obj, do_unlink=True)
                        except Exception:
                            pass
                        # Drop the orphaned copied datablock so the strip leaves no residue.
                        if (
                            copied_data is not None
                            and getattr(copied_data, "users", 0) == 0
                        ):
                            for coll in (
                                getattr(bpy.data, "meshes", None),
                                getattr(bpy.data, "curves", None),
                            ):
                                try:
                                    if coll is not None and copied_data.name in coll:
                                        coll.remove(copied_data)
                                        break
                                except Exception:
                                    pass
            finally:
                if wants_animation:
                    # Armed takes are sticky until cleared (``apply_takes``' own
                    # contract): left armed, the next export would split a file the
                    # caller never asked to split. Covers BOTH export paths.
                    btk.FbxUtils.reset_takes()
        finally:
            btk.FbxUtils.end_export()

    def _usd_options(
        self, params: Dict[str, Any], objects: Optional[List[Any]] = None
    ) -> Dict[str, Any]:
        """Blender ``wm.usd_export`` options derived from the bridge params.

        :attr:`btk.UsdUtils.INTERCHANGE_EXPORT_OPTIONS` (the pull route's
        live-verified set, reasons documented there), not a new guess.

        Params map where USD has a native answer and are reported where it has
        none: ``INCLUDE_MATERIALS`` off is ``export_materials=False`` (no strip
        copies needed); ``INCLUDE_ANIMATION`` samples only the frames that carry
        motion (:meth:`btk.UsdUtils.sampling_frame_range`, threaded through as
        ``frame_range``); ``TRIANGULATE`` maps to ``triangulate_meshes``;
        ``INCLUDE_LIGHTS``, where the send says it, to ``export_lights``;
        ``EMBED_TEXTURES`` has no USD equivalent and is logged as inert. Option
        names this Blender doesn't know are dropped by the engine's RNA filter.
        """
        options = dict(
            btk.UsdUtils.INTERCHANGE_EXPORT_OPTIONS,
            export_materials=bool(params.get("INCLUDE_MATERIALS", True)),
            triangulate_meshes=bool(params.get("TRIANGULATE", False)),
            # The FBX twin of this knob (``apply_unit_scale``): Maya reads a USD
            # layer in its own cm without converting (mayaUsd 0.30 has no unit
            # conversion on import -- probed), so a Maya-bound layer is written
            # in centimeters. The exporter encodes it exactly as the FBX route
            # lands: a scale of 100 on the ROOT transforms, children untouched,
            # world bounds correct. Off keeps meters (the raw numeric values).
            convert_scene_units=(
                "CENTIMETERS" if params.get("APPLY_UNIT_SCALE", True) else "METERS"
            ),
        )
        if "INCLUDE_LIGHTS" in params or self.include_lights:
            # Said by the send: the light prims as the FBX writes the light
            # objects. Unsaid, the exporter's own default stands.
            options["export_lights"] = self._includes_lights(params)
        if self._includes_animation(params):
            frame_range = btk.UsdUtils.sampling_frame_range(objects)
            if frame_range:
                options["export_animation"] = True
                options["frame_range"] = frame_range
        if not bool(params.get("EMBED_TEXTURES", True)):
            self.logger.info(
                "USD references the original texture files; EMBED_TEXTURES does "
                "not apply (a .usdz package would embed them)."
            )
        return options

    def _export_usd(
        self, objects: List[Any], usd_path: str, params: Dict[str, Any]
    ) -> None:
        """Export *objects* to *usd_path* with USD options derived from *params*.

        The USD twin of :meth:`_export_fbx`. No strip path: ``INCLUDE_MATERIALS``
        off is a native exporter flag, so the originals are never copied. No
        ``data_export`` carrier rides it (:meth:`btk.UsdUtils.export` leaves
        every one out): the records travel with the FBX route.

        Refuses linked duplicates unless :attr:`usd_flattens_instances`: the
        export is flat, so every duplicate would arrive as its own independent
        mesh -- the silent structural loss FBX never has, and the reason the USD
        carrier stays opt-in. The refusal names the meshes and the route that
        works.
        """
        linked = self._linked_duplicates(objects)
        if linked:
            copies = sum(len(users) for users in linked.values())
            detail = f"{copies} object(s) share {len(linked)} mesh(es): " + ", ".join(
                sorted(linked)
            )
            if not self.usd_flattens_instances:
                raise RuntimeError(
                    "The USD carrier exports FLAT -- linked duplicates would not "
                    f"survive the hand-off ({detail}). Send via FBX, which carries "
                    "instancing natively, or make the duplicates single-user first."
                )
            self.logger.warning(
                f"USD carrier: linked duplicates are flattened for this hand-off ({detail})."
            )

        # Inside the export bracket, like the FBX send (mirror of mayatk's): a
        # session stager such as the shadow preview stands down for the write
        # and comes back once the file exists.
        with btk.FbxUtils.export_prepared(stagers=self._export_stagers()):
            usd_opts = self._usd_options(params, objects)
            frame_range = usd_opts.pop("frame_range", None)
            btk.UsdUtils.export(
                filepath=usd_path,
                objects=list(objects),
                selection_only=True,
                frame_range=frame_range,
                # The stage states the scene's unit, as the FBX write scales
                # by it, unless the bridge writes raw values.
                apply_unit_scale=bool(params.get("APPLY_UNIT_SCALE", True)),
                **usd_opts,
            )

    @staticmethod
    def _linked_duplicates(objects) -> Dict[str, List[str]]:
        """``{mesh datablock name: [object names sharing it]}`` among *objects*.

        Sharing WITHIN the export set only: a mesh also worn by an object outside
        the set still leaves as one prim, which is no loss. Outside Blender (the
        engine-surface tests) there is nothing to inspect and the answer is
        empty.
        """
        try:
            import bpy
        except ImportError:
            return {}
        users: Dict[str, List[str]] = {}
        for o in objects or []:
            obj = bpy.data.objects.get(o) if isinstance(o, str) else o
            data = getattr(obj, "data", None)
            if obj is None or data is None or getattr(obj, "type", None) != "MESH":
                continue
            users.setdefault(data.name, []).append(obj.name)
        return {mesh: names for mesh, names in users.items() if len(names) > 1}


class BridgeHost:
    """What a bridge panel asks of Blender: a Scope's objects, what a send of them
    ships, and where an optional package installs.

    The host half of tentacle's shared bridge panels (``slots/tools/_bridge``),
    reached as ``btk.BridgeHost``. Mirror of mayatk's ``BridgeHost`` by name and
    signature. Stateless: each call reads the file it is made in.
    """

    @staticmethod
    def resolve_scope(scope: str, bridge=None) -> List[Any]:
        """The objects a ``SCOPE`` word names (``uitk.bridge.Parameters.scope_spec``).

        ``"selected"`` is the default AND the fallback for an unknown word: an
        unrecognized scope must never silently widen a send to the whole scene.
        The precedence is :class:`pythontk.HandoffScope`'s; this supplies
        Blender's scene reads.

        Parameters:
            scope: ``"selected"``, ``"all"`` or ``"visible"``.
            bridge: The panel's engine, or ``None``. Entire Scene asks its
                whole-scene hook first (``BlenderExportMixin._scene_objects``: the
                CURRENT scene's objects, unfiltered by type, so empties and
                armatures reach the exporter and the hierarchy does not flatten on
                the far side). With no engine, or one whose hook does not answer
                (an RPC baker's), Entire Scene is the scene's meshes.

        Returns:
            The objects in scope.
        """

        def scene_hook():
            hook = getattr(bridge, "_scene_objects", None)
            return hook() if hook is not None else None

        def scene_meshes():
            import bpy

            return [o for o in bpy.context.scene.objects if o.type == "MESH"]

        return ptk.HandoffScope.resolve(
            scope,
            selected=lambda: btk.selected_objects(),
            all=(scene_hook, scene_meshes),
            # The export mixin's static read, with or without an engine: one
            # implementation of "visible".
            visible=lambda: BlenderExportMixin._visible_objects(),
        )

    @staticmethod
    def scope_closure(objects, params: Optional[Dict[str, Any]] = None) -> List[Any]:
        """What a send of the scoped *objects* ships: their hierarchy closure.

        Blender's FBX writes exactly the objects it is handed, never their
        children, while Maya's export-selection writes the subtree: a scoped group
        Empty used to ship alone (measured on the RizomUV send). The rule is
        :meth:`BlenderExportMixin.scope_closure`'s, Visible Only included, and it
        is idempotent: a bridge that closes again in its own produce step loses
        nothing.

        Parameters:
            objects: What :meth:`resolve_scope` returned.
            params: The send's parameters; only ``SCOPE`` is read.

        Returns:
            The closed object list (*objects* unchanged outside Blender).
        """
        return BlenderExportMixin.scope_closure(objects, params)

    @staticmethod
    def install_package(spec: str) -> None:
        """Install the pip requirement *spec* where Blender imports it from.

        Blender's bundled interpreter keeps the user site off ``sys.path``, so a
        ``pip install --user`` would succeed and stay unimportable. This installs
        into Blender's per-version user modules (on ``sys.path``) through the
        bundled interpreter (:meth:`CoreUtils.ensure_packages`). Keyed by the whole
        requirement: a floor (``somepackage>=1.0``) never imports under that key, so
        pip runs for it and an older release is upgraded (the floor check itself is
        the caller's).

        Parameters:
            spec: A requirement, e.g. ``somepackage>=1.0``.
        """
        from blendertk.core_utils._core_utils import CoreUtils

        CoreUtils.ensure_packages({spec: spec.replace("-", "_")})
