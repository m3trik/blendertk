# !/usr/bin/python
# coding=utf-8
"""Live preview for the tentacle Blender tool panels: Blender's preview session.

The widgets and the lifecycle -- the enable checkbox, the commit button, the
window's show / hide hooks, Select Result, the error popup -- are uitk's
``PreviewController``, shared with mayatk; :class:`Preview` is it bound to
:class:`BlenderPreviewSession`, the scene half written here, built on
**snapshot/restore** where mayatk's is a node-diff ``CleanupContract``.

On enable the session captures the current selection and notes how each object a pass may
write stands: the captured ones, their linked duplicates and what is parented to either.
Each pass then runs ``operation.perform_operation(objects)`` on copies that stand in for the
objects' data and actions, so the originals are never written. ``refresh()`` puts everything
back and re-runs (wire it to every parameter widget). Commit puts everything back too and runs
the operation once on the originals, so whatever else reads their data still does, as a
**single undo step**; un-checking puts everything back.

The preview is **optional**: the commit button is live from the start and a click with the
preview off runs the operation once on the current selection. Panels that must not commit
blind pass ``require_preview=True`` (button dead until the preview is on).

Constraints on ``perform_operation(objects)`` authors:
  - It may create objects/collections/datablocks freely — rollback removes what a pass made,
    and nothing a person made or renamed meanwhile.
  - It may write the captured objects: their data, keys, transform, parent and custom
    properties are restored, and a deleted one is made again with those, in its
    collections. Their modifiers, constraints and drivers are not.
  - It may move their linked duplicates and what is parented to either (a moved origin
    does): the same is restored for these.
  - It must NOT mutate any other object (its state isn't noted and won't be restored).
    If the operation unavoidably does (a custom prop
    on a shared carrier object, a file written to disk), pass ``restore_func`` — called
    once after the rollback that DISCARDS the preview (un-check or failure; never on
    commit) so the operation can repair that out-of-snapshot state itself.
  - Raise with a clear message for user-facing failures — the message lands in
    ``message_func`` and the preview switches itself off.

No Qt import, and ``bpy`` is imported in the call bodies: the class imports and binds its
duck-typed widgets headless.
"""

import contextlib

import uitk


class BlenderPreviewSession:
    """Blender's scene half of a preview (:class:`uitk.PreviewSession`).

    A pass runs on the captured objects, their data and actions copies that stand in for the
    originals; a rollback removes what it created and puts each object it may have written
    back as it stood at the enable. One a tool deletes (``CoreUtils._delete_object``) is set aside
    until a rollback; one that went otherwise is made again, without its modifiers and constraints.
    A commit runs the operation on the originals: the controller's undo step pushes it. Objects and
    collections are held by their ``session_uid``, which a rename keeps.

    Parameters:
        operation: The operation, ``perform_operation(objects)``. One that writes the data of what is
            under the objects too says so by a true ``MUTATES_CHILDREN``.
    """

    #: The datablocks a pass can leave without a user, by their name in ``bpy.data``.
    _MADE = ("meshes", "curves", "actions")

    def __init__(self, operation):
        self.operation = operation
        self._captured = []  # captured selection
        self._active = None
        self._states = []  # each object a pass may write, as it stood
        self._written = []  # the data and actions of those, the originals
        self._stands = {}  # original: (what stands in for it, its name, its fake user)
        self._aside = []  # what a pass deleted: (object, its name)
        self._frame = None
        self._made = set()  # what the passes since the last rollback created
        self._renamed = []  # what they renamed: (what, its name before, the one it got)

    @property
    def captured_objects(self):
        """The names of the objects the preview captured."""
        return [obj.name for obj in self._objects()]

    # ------------------------------------------------------ PreviewSession
    def selection(self):
        """The selected objects, in OBJECT mode: the whole workflow is object-level
        (rollback replaces datablocks and runs object-selection ops, unsafe under a
        live edit session). Read from the view layer: robust from the Qt-pump timer
        context. Sculpt Mode is left here, before the commit's step opens, so what an undo
        of that goes back to is taken first."""
        from blendertk.core_utils._core_utils import CoreUtils

        if CoreUtils.selected_objects():
            CoreUtils._undo_ahead("Preview")
        self._ensure_object_mode()
        return CoreUtils.selected_objects()

    def begin(self, objects):
        """Note how what a pass may write stands. The controller runs the operation's
        ``prepare_operation`` (a fork of linked data) BEFORE this, so a rollback keeps that."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        self._captured = [o.session_uid for o in objects]
        active = CoreUtils.active_object()  # the window's layer, not the default
        self._active = active.session_uid if active else None
        self._frame = bpy.context.scene.frame_current_final
        under = {child for o in objects for child in o.children_recursive}
        given = {*objects, *(under if getattr(self.operation, "MUTATES_CHILDREN", False) else ())}
        shared = {o.data for o in given if o.data}
        written = {*given, *(o for o in bpy.data.objects if o.data in shared)}
        self._states = [
            self._state(o) for o in bpy.data.objects if o in written or o in under or o.parent in written
        ]
        actions = [o.animation_data and o.animation_data.action for o in written]
        self._written = [
            held for held in {*shared, *actions} if held is not None and held.is_editable
        ]

    def run(self):
        """One pass over the captured objects, the captured selection and active
        object in place first (the operation may read them). It takes no undo step, whatever
        the operation pushes: the commit's holds the result, a rollback takes it back."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils, _CoreUtilsInternal

        self._restore_selection()
        self._stand_in()
        before = self._names()
        _CoreUtilsInternal._set_aside = self._aside
        try:
            with CoreUtils.undo_chunk(may_cancel=True) as step:
                step.cancel()
                self.operation.perform_operation(self._objects())
        finally:
            _CoreUtilsInternal._set_aside = None
            after = self._names()
            self._made |= after.keys() - before.keys()
            self._renamed += [(uid, before[uid], name) for uid, name in after.items() if before.get(uid, name) != name]
        bpy.context.view_layer.update()

    def rollback(self):
        """Remove what the passes created and put back each object they may have written."""
        if not self._states:
            return
        import bpy

        self._ensure_object_mode()
        for kind in ("objects", "collections"):  # first: what was made may have the name of what goes back
            held = getattr(bpy.data, kind)
            for made in [m for m in held if m.session_uid in self._made]:
                held.remove(made, do_unlink=True)
        for obj, name in self._aside:
            obj.name = name
        standing = self._by_uid(bpy.data.objects, bpy.data.collections)
        for uid, name, given in reversed(self._renamed):
            if uid in standing and standing[uid].name == given:  # else a person has named it since
                standing[uid].name = name
        self._stand_down()
        for state in self._states:  # all of them first: one may be another's parent
            obj = standing.get(state["uid"])
            aside = any(obj == held for held, _name in self._aside)
            if obj is None:
                obj = bpy.data.objects.new(state["name"], state["data"])
                self._remade(state["uid"], obj.session_uid)
            elif not aside:
                continue
            for home in state["collections"]:
                (standing.get(home) or bpy.context.scene.collection).objects.link(obj)
        self._aside.clear()
        standing = self._by_uid(bpy.data.objects)
        for state in self._states:
            self._put_back(standing[state["uid"]], state, standing)
        orphans = [  # what the passes made and nothing holds now: it would leak per refresh
            made
            for kind in self._MADE
            for made in getattr(bpy.data, kind)
            if made.users == 0 and made.session_uid in self._made
        ]
        if orphans:
            bpy.data.batch_remove(orphans)
        self._made, self._renamed = set(), []
        scene = bpy.context.scene
        if scene.frame_current_final != self._frame:  # each stands as at that other frame
            self._frame = scene.frame_current_final
            scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
            self._states = [
                self._state(standing[state["uid"]]) for state in self._states
            ]
        bpy.context.view_layer.update()

    def discard(self, reselect):
        """Drop the snapshot, the captured selection back first with *reselect*."""
        if reselect:
            self._restore_selection()
        self._forget()

    def commit(self):
        """Run the operation once on the originals, put back first. The copies are not kept: a driver,
        a material or a property that reads an original would lose it."""
        self.rollback()
        self._restore_selection()
        self.apply(self._objects())
        self._forget()

    def apply(self, objects):
        """Run the operation once over *objects*."""
        from blendertk.core_utils._core_utils import CoreUtils

        with CoreUtils.undo_chunk():  # the step it is part of changes the scene from here
            self.operation.perform_operation(list(objects))

    @staticmethod
    def undo_step(name):
        """ONE undo step named *name*, nested operators' own steps folded in
        (``CoreUtils.undo_chunk``)."""
        from blendertk.core_utils._core_utils import CoreUtils

        return CoreUtils.undo_chunk(name, may_cancel=True)

    @staticmethod
    def unrecorded():
        """Blender records a step only when one is pushed, which a discard never does:
        nothing to suspend."""
        return contextlib.nullcontext()

    def select_result(self, checkbox, results, committed):
        """:meth:`Preview.apply_result_selection`, in OBJECT mode."""
        self._ensure_object_mode()
        Preview.apply_result_selection(checkbox, results)

    # ------------------------------------------------------------ internals
    @staticmethod
    def _ensure_object_mode():
        """The preview workflow is object-level: rollback replaces datablocks and runs
        object-selection ops, both unsafe under a live edit session. Unlike the
        ``_object_mode`` guard this does NOT restore the prior mode — restoring EDIT
        after a pass would re-create the hazard on the next rollback."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        # the window's view layer + context (windowless: the scene's default layer,
        # and mode_set's poll fails)
        with CoreUtils.window_context_override():
            active = bpy.context.view_layer.objects.active
            if active and active.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")

    def _objects(self):
        """The captured selection as it stands: a rollback may have made one again."""
        import bpy

        standing = self._by_uid(bpy.data.objects)
        return [standing[uid] for uid in self._captured if uid in standing]

    @staticmethod
    def _by_uid(*collections):
        """``{session_uid: datablock}`` of what *collections* of ``bpy.data`` hold."""
        return {held.session_uid: held for collection in collections for held in collection}

    @classmethod
    def _names(cls):
        """``{session_uid: name}`` of each datablock a pass can make."""
        import bpy

        kinds = (getattr(bpy.data, kind) for kind in ("objects", "collections", *cls._MADE))
        return {uid: held.name for uid, held in cls._by_uid(*kinds).items()}

    def _remade(self, was, now):
        """Know the object *was*, which a pass removed, as *now*, made in its place."""
        self._captured = [now if uid == was else uid for uid in self._captured]
        self._active = now if self._active == was else self._active
        for state in self._states:
            state["uid"] = now if state["uid"] == was else state["uid"]
            above, *how = state["parent"]
            state["parent"] = (now if above == was else above, *how)

    def _restore_selection(self):
        """Select the captured objects, the captured active one active (none
        captured: the selection is left alone)."""
        if not self._captured:
            return
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        CoreUtils.select(self._objects())
        active = self._by_uid(bpy.data.objects).get(self._active)
        if active is not None:
            view_layer = CoreUtils.active_view_layer()
            try:
                view_layer.objects.active = active
            except RuntimeError:  # not in the window's layer
                pass

    @staticmethod
    def _use(old, new):
        """Have all that uses *old* use *new*. By hand for what objects draw: ``user_remap`` takes along the
        link its shape keys have to it, which a save then reports as broken."""
        import bpy

        if isinstance(old, bpy.types.Action):
            old.user_remap(new)
            return
        for obj in bpy.data.objects:
            if obj.data == old:
                obj.data = new

    def _stand_in(self):
        """Put a copy in the place of each datablock a pass may write, under its name:
        whatever used the original uses the copy. A file saved meanwhile holds the copy alone,
        as Blender writes only what is used."""
        for held in self._written:
            name, fake, stand = held.name, held.use_fake_user, held.copy()
            self._use(held, stand)
            held.name, held.use_fake_user = f".previewed {name}", False
            stand.name, stand.use_fake_user = name, fake
            self._stands[held] = (stand, name, fake)

    def _stand_down(self):
        """Put each original back where its copy stands, the copy removed."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        for held, (stand, name, fake) in self._stands.items():
            if CoreUtils._is_there(stand):  # the operation may have removed it
                self._use(stand, held)
                bpy.data.batch_remove([stand])
            held.name, held.use_fake_user = name, fake
        self._stands = {}

    @staticmethod
    def _values(obj) -> dict:
        """What an object holds itself of its place, and its custom properties."""
        from blendertk.core_utils._core_utils import CoreUtils

        values = {name: getattr(obj, name) for name in ("rotation_mode", *CoreUtils._TRANSFORM)}
        notes = {key: obj[key] for key in obj.keys()}
        for held in (values, notes):
            for name, value in held.items():
                plain = getattr(value, "to_dict", None) or getattr(value, "to_list", None)
                if plain:
                    held[name] = plain()
                elif not isinstance(value, (str, bytes)) and hasattr(value, "__len__"):
                    held[name] = tuple(value)
        return {
            "parent": (obj.parent and obj.parent.session_uid, obj.parent_type, obj.parent_bone, tuple(obj.parent_vertices)),
            "inverse": obj.matrix_parent_inverse.copy(),
            "values": values,
            "notes": notes,
        }

    @classmethod
    def _state(cls, obj) -> dict:
        """How *obj* stands: what :meth:`_put_back` puts back."""
        motion = obj.animation_data
        slot = motion and motion.action_slot
        return {
            "uid": obj.session_uid,
            "name": obj.name,
            "data": obj.data,
            "collections": [home.session_uid for home in obj.users_collection],
            "action": motion and motion.action,
            "slot": slot and slot.identifier,
            **cls._values(obj),
        }

    @classmethod
    def _put_back(cls, obj, state, standing):
        """Have *obj* stand as *state* says, among the objects *standing* (by ``session_uid``), what
        is as it was left alone."""
        if obj.data != state["data"]:
            obj.data = state["data"]
        motion = obj.animation_data
        if state["action"] and (motion is None or motion.action != state["action"]):
            motion = motion or obj.animation_data_create()
            motion.action = state["action"]
            if state["slot"]:
                motion.action_slot = motion.action.slots[state["slot"]]
        now = cls._values(obj)
        if now["parent"] != state["parent"]:
            above, kind, bone, vertices = state["parent"]
            obj.parent = standing.get(above)
            obj.parent_type, obj.parent_bone, obj.parent_vertices = kind, bone, vertices
        if obj.matrix_parent_inverse != state["inverse"]:
            obj.matrix_parent_inverse = state["inverse"]
        for name, value in state["values"].items():
            if now["values"][name] != value:
                setattr(obj, name, value)
        for key in now["notes"].keys() - state["notes"].keys():
            del obj[key]
        for key, value in state["notes"].items():
            if key not in now["notes"] or now["notes"][key] != value:
                obj[key] = value

    def _forget(self):
        self._states, self._written, self._stands, self._aside = [], [], {}, []
        self._captured, self._active, self._frame = [], None, None
        self._made, self._renamed = set(), []


class Preview(uitk.PreviewController):
    """Snapshot-based live preview: ``Preview(slot, ui.chk000, ui.b000, ...)``.

    :class:`uitk.PreviewController` bound to :class:`BlenderPreviewSession`
    (its session, plus the host's Select Result primitive; the signature and
    every lifecycle method are the controller's). Mirror of mayatk's ``Preview``.
    """

    SESSION_CLASS = BlenderPreviewSession

    @staticmethod
    def apply_result_selection(widget, results):
        """Select the operation's result(s), or deselect them, per a Select Result checkbox
        -- mirror of mayatk's ``Preview.apply_result_selection``.

        Checked, the results become the selection (the first one active); unchecked, they are
        deselected, as an operation can leave its result selected. A result a rollback removed
        is skipped, and a dead widget reads as checked.

        Parameters:
            widget: The Select Result checkbox (``isChecked``).
            results: The result object(s) or object name(s).
        """
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        if results is None:
            results = []
        elif isinstance(results, (str, bpy.types.ID)):
            results = [results]
        objects = []
        for result in results:
            try:
                name = result if isinstance(result, str) else result.name
            except ReferenceError:  # removed by a rollback
                continue
            obj = bpy.data.objects.get(name)
            if obj is not None:
                objects.append(obj)
        if not objects:
            return
        try:
            select = widget.isChecked()
        except Exception:
            select = True
        CoreUtils.select(objects, mode="replace" if select else "remove")
