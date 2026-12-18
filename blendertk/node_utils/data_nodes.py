# !/usr/bin/python
# coding=utf-8
"""The Blender scene store -- mirror of mayatk's ``node_utils.data_nodes``.

Same class name, same ``ptk.SceneStoreBase`` contract, so a producer ported
across DCCs changes nothing but the store it is handed.  Two carriers, each
the primitive that makes its guarantee structural:

- :attr:`ptk.Scope.PRIVATE` records live in ONE scene ID property group,
  ``scene["data_internal"]``.  A scene ID property is outside every
  object-set export by construction, so a current file has nothing to
  exclude by name from an export set; it draws no Outliner row; and it is
  where the shots and key-stash records had always lived
  (``scene["shot_store"]``).  A file saved before the group is folded into it
  on the first private write: the pre-2026-09-18 ``data_internal`` Empty's
  custom properties and the two top-level scene properties move over, then
  the Empty is removed.  Until then the export sets still drop that Empty by
  name, and reads find its records without migrating anything.  Only this
  file's OWN objects are carriers: a library-linked ``data_internal`` holds
  the library's records, and a linked ``data_export`` is listed
  (:meth:`DataNodes.get_export_nodes`) but never written.
- :attr:`ptk.Scope.DELIVERABLE` records are custom properties on the
  ``data_export`` Empty, which Blender's FBX exporter writes as user
  properties (``use_custom_props`` on) -- the same in-band surface Unity
  hands an importer through ``OnPostprocessGameObjectWithUserProperties``.  The Empty stays
  visible and selectable: a ``use_selection`` export can only ship what it
  can select.  Only a ROOT-level ``data_export`` is the scene's
  (``ptk.SceneStoreBase.is_scene_carrier``, mayatk's ``DataNodes._resolve``):
  one parented under a group is a module's own and is never adopted, written
  over or deleted.  Blender's names are unique, so while a module's holds the
  name the scene's cannot be made: a write is refused, saying the fix
  (``ptk.SceneStoreBase.WriteRefused``).

``import bpy`` is deferred into the call bodies (no import side effects).
"""

import logging
import os
from typing import Any, ClassVar, Dict, List, Mapping, Optional, Tuple

import pythontk as ptk

_Scope = ptk.Scope
logger = logging.getLogger(__name__)


class DataNodes(ptk.SceneStoreBase):
    """Blender's scene store: the ``data_internal`` scene property group and
    the ``data_export`` Empty behind ``ptk.SceneStoreBase``."""

    #: The carriers' names, as ``ptk.SceneStoreBase.NAMES`` declares them.
    INTERNAL = ptk.SceneStoreBase.NAMES[_Scope.PRIVATE]
    EXPORT = ptk.SceneStoreBase.NAMES[_Scope.DELIVERABLE]
    #: ``{(library path, mtime): its private records}`` -- one linked read per
    #: file (:meth:`_library_scene_values`).
    _LIBRARY_SCENE_VALUES: Dict[tuple, Dict[str, Any]] = {}
    #: The path records as ``save_pre`` found them, until ``save_post`` /
    #: ``save_post_fail`` says whether the open file moved
    #: (:meth:`_rebase_before_save`).
    _PENDING: Optional[Dict[tuple, Optional[str]]] = None
    #: The files a fork's commit took from the session's retiring list
    #: (``ptk.PendingFiles.take_retiring``), until ``save_post`` says whether
    #: it was a Save Copy -- the open file's, back for its next save -- or a
    #: Save As (:meth:`_restore_after_copy`).
    _HELD_RETIRING: List[str] = []
    #: ``{normcased file: the scene it stands in for}`` (:meth:`set_scene_source`).
    _scene_sources: ClassVar[Dict[str, str]] = {}
    #: The session's workspace pin -- Blender's analog of Maya's
    #: ``workspace -o``, set through ``EnvUtils.set_current_workspace``; held
    #: here so the project rule (:meth:`scene_project_root`) resolves at the
    #: lowest part that owns the scene path.
    _session_root: ClassVar[Optional[str]] = None

    #: Top-level scene properties the shots and key-stash records lived under
    #: before the group; folded into it on the first write.
    _LEGACY_SCENE_KEYS = (
        ptk.SceneRecords.SHOT_STORE.key,
        ptk.SceneRecords.KEY_STASH.key,
    )

    # ------------------------------------------------------------------
    # The private carrier: one scene ID property group
    # ------------------------------------------------------------------

    @staticmethod
    def _scene():
        try:
            import bpy
        except ImportError:
            return None
        return bpy.context.scene

    @staticmethod
    def _local_object(name: str):
        """This file's OWN object named *name*, else ``None``.

        ``bpy.data.objects.get(name)`` returns a LIBRARY object when the file
        has no local one of that name (measured 2026-09-18), and a linked
        module's carrier is the library's: its private records are not this
        file's, and it is not this file's to write.  The ``(name, None)`` key
        asks for the local one only.
        """
        import bpy

        return bpy.data.objects.get((name, None))

    @classmethod
    def _private_group(cls, create: bool = False):
        """The ``data_internal`` property group, else ``None``.

        With *create* (a write, which always runs where Blender allows data
        edits) a pre-group file is folded in first and the group is created on
        demand.  Without it nothing is written: a READ can come from a context
        Blender forbids data edits in (a panel draw), so it never migrates --
        :meth:`_legacy_values` supplies what an unfolded file still holds.
        """
        scene = cls._scene()
        if scene is None:
            return None
        if create:
            cls._fold_legacy()
            group = scene.get(cls.INTERNAL)
            return group if group is not None else cls._new_group(scene)
        return scene.get(cls.INTERNAL)

    @classmethod
    def _legacy_values(cls) -> Dict[str, Any]:
        """What an UNFOLDED file holds in the pre-group locations -- the
        ``data_internal`` Empty's properties and the top-level ``shot_store`` /
        ``key_stash`` scene properties -- read without writing anything."""
        scene = cls._scene()
        if scene is None:
            return {}
        found: Dict[str, Any] = {}
        legacy = cls._local_object(cls.INTERNAL)
        if legacy is not None:
            found.update(cls._object_values(legacy))
        for key in cls._LEGACY_SCENE_KEYS:
            if key in scene.keys():
                found.setdefault(key, cls._jsonable(scene.get(key)))
        return found

    @classmethod
    def _legacy_value(cls, key: str) -> Any:
        """The one pre-group value :meth:`read` asks about -- the legacy
        Empty's, else the top-level scene property's -- looked up alone rather
        than by dumping every legacy record (a store polls its record)."""
        scene = cls._scene()
        if scene is None:
            return None
        legacy = cls._local_object(cls.INTERNAL)
        value = legacy.get(key) if legacy is not None else None
        if value is None and key in cls._LEGACY_SCENE_KEYS:
            value = scene.get(key)
        return value

    @classmethod
    def _new_group(cls, scene):
        """Create the empty group on *scene* and return it."""
        scene[cls.INTERNAL] = {}
        return scene[cls.INTERNAL]

    @classmethod
    def _fold_legacy(cls) -> None:
        """One-time fold of a file saved before the group: each local scene's
        top-level ``shot_store`` / ``key_stash`` properties move into that
        scene's group, the ``data_internal`` Empty's custom properties are
        copied into EVERY local scene's group, and the Empty is removed.

        Every scene, not the current one alone: the Empty was file-global, so
        each scene read its records (:meth:`read`), and folding them into one
        scene before removing it cost every other scene its emissive registry
        and bake manifests.  A legacy value REPLACES the group's: a fold
        removes every local legacy source, so one found beside the group was
        written after it -- by an older blendertk that reopened the file -- and
        is the newer record (:meth:`read` agrees).  A library-linked Empty or
        scene is not a source at all (:meth:`_local_object`)."""
        import bpy

        legacy = cls._local_object(cls.INTERNAL)
        values = cls._object_values(legacy) if legacy is not None else {}
        for scene in bpy.data.scenes:
            if scene.library is not None:
                continue
            top = [k for k in cls._LEGACY_SCENE_KEYS if k in scene.keys()]
            if not top and not values:
                continue
            group = scene.get(cls.INTERNAL)
            if group is None:
                group = cls._new_group(scene)
            # Top-level first, so the Empty wins a key both hold, as in a read.
            for key in top:
                group[key] = scene[key]
                del scene[key]
            for key, value in values.items():
                group[key] = value
        if legacy is not None:
            bpy.data.objects.remove(legacy, do_unlink=True)

    # ------------------------------------------------------------------
    # The deliverable carrier: the ``data_export`` Empty
    # ------------------------------------------------------------------

    @classmethod
    def _export_object(cls, create: bool = False):
        """The scene's ``data_export`` Empty (created + linked to the scene
        when *create*), else ``None``.

        The scene's is the ROOT-level one (``ptk.SceneStoreBase.is_scene_carrier``,
        mirror of mayatk's ``_resolve``): a ``data_export`` parented under a
        group is a module's own, and is never returned. Its name is taken,
        and Blender's names are unique, so with *create* the scene's cannot be
        made beside it: the write is refused (:attr:`WriteRefused`), saying
        the fix, and the module's node is left as it is.

        Heals an *unlinked* carrier on the create path: ``bpy.data.objects``
        can hold an Empty no collection references (its collection was
        deleted) -- writes to it would succeed while the exporter never ships
        it, so a carrier about to be written is relinked into the scene.

        Raises:
            WriteRefused: With *create*, when a module's parented carrier
                holds the name.
        """
        import bpy

        obj = cls._local_object(cls.EXPORT)
        if obj is not None and not cls.is_scene_carrier(
            obj.name, root_level=obj.parent is None
        ):
            if create:
                raise cls.WriteRefused(cls._taken_message(obj))
            return None
        if obj is None:
            if create:
                obj = bpy.data.objects.new(cls.EXPORT, None)  # None data -> Empty
                bpy.context.scene.collection.objects.link(obj)
                cls.conceal([obj])
        elif create and bpy.context.scene not in obj.users_scene:
            # By identity, not name: a linked module's carrier shares the name.
            bpy.context.scene.collection.objects.link(obj)
        return obj

    @classmethod
    def conceal(cls, objects) -> None:
        """Keep every ``data_export`` among *objects* (an import's, a module's
        too) out of the viewport: pipeline plumbing, not the artist's content.
        The Outliner still lists it; Blender has no way to keep an object out
        of it. A linked one is its library's, and stays as it is.

        ``hide_viewport``, not the view layer's eye, which Show Hidden Objects
        clears. Called where one is made or imported, and after a write, which
        shows it for itself (``FbxUtils._carriers_shippable``): a record
        written during one must not hide it."""
        for obj in objects:
            if obj.library is None and cls.is_carrier(obj.name):
                obj.hide_viewport = True

    @classmethod
    def _taken_message(cls, obj) -> str:
        """Why a deliverable write is refused while *obj* -- a module's own
        ``data_export``, parented -- holds the name, and what fixes it."""
        return (
            f"The scene's records were not written: this file has no root-level "
            f"'{cls.EXPORT}', and the name is taken by the one parented under "
            f"'{obj.parent.name}', a module's own carrier, which is never "
            f"written over. Rename or unparent that module's '{cls.EXPORT}', or "
            f"bring the module in through an import that renames its carrier, "
            f"then publish again."
        )

    @classmethod
    def get_internal_node(cls, create: bool = True):
        """The ``data_internal`` scene property group (created when *create*).

        Mirror of ``mtk.DataNodes.get_internal_node`` at the behavior level:
        the private carrier, resolved without creating it when *create* is
        False.  A property group, not an object, since 2026-09-18 (see the
        module docstring); it supports ``[]``, ``.get`` and ``.keys()``.
        """
        return cls._private_group(create=create)

    @classmethod
    def ensure_internal(cls):
        """Get or create the ``data_internal`` property group (folding an
        unfolded file in first). Idempotent."""
        return cls._private_group(create=True)

    @classmethod
    def get_export_node(cls, create: bool = True):
        """The scene's ``data_export`` Empty, the root-level one (created +
        linked to the scene when *create*); ``None`` when the scene has none.
        A module's parented ``data_export`` is never it: with *create*, while
        one holds the name, :attr:`WriteRefused` is raised (:meth:`_export_object`)."""
        return cls._export_object(create=create)

    @classmethod
    def get_export_nodes(cls) -> List[Any]:
        """Every ``data_export`` carrier in the file, the file's own first
        (mirror of ``mtk.DataNodes.get_export_nodes``).

        The plural of :meth:`get_export_node`, and a different question: the
        carrier to WRITE to collapses to this file's own, but what the file
        CARRIES does not -- a library-linked module keeps its records on its
        own ``data_export`` (Blender's analog of Maya's referenced
        ``NS:data_export``).  Linked carriers follow the file's own, ordered
        by library path.  Creates nothing.
        """
        try:
            import bpy
        except ImportError:
            return []
        found = [o for o in bpy.data.objects if o.name == cls.EXPORT]
        return sorted(
            found,
            key=lambda o: (o.library is not None, getattr(o.library, "filepath", "")),
        )

    @classmethod
    def ensure_export(cls):
        """Get or create the ``data_export`` Empty. Idempotent. Returns the object.

        Mirror of ``mtk.DataNodes.ensure_export`` (there a locked, hidden
        transform; here an Empty kept out of the viewport, :meth:`conceal`).

        Raises:
            WriteRefused: A module's parented ``data_export`` holds the name
                (:meth:`_export_object`).
        """
        return cls._export_object(create=True)

    # ------------------------------------------------------------------
    # The store contract (ptk.SceneStoreBase)
    # ------------------------------------------------------------------

    @classmethod
    def _carrier(cls, scope: ptk.Scope, create: bool = False):
        """The carrier of *scope*. The private one's first touch in a session
        installs the path hook (:meth:`ensure_path_rebase`): its records are
        what the hook keeps spelled for where the file is written."""
        if _Scope(scope) is _Scope.PRIVATE:
            cls.ensure_path_rebase()
            return cls._private_group(create=create)
        try:
            import bpy  # noqa: F401
        except ImportError:
            return None
        return cls._export_object(create=create)

    @classmethod
    def discard_if_empty(cls, scope: ptk.Scope) -> bool:
        """Remove the ``data_export`` Empty when every property it holds is
        an empty string, nothing keys one, and nothing hangs under it (a
        staged proxy) -- what an export leaves that made it only for a record
        it then cleared (the transient materials) -- so the file is left as
        the export found it. A linked carrier is its library's, and stays.
        Mirror of mayatk's."""
        if _Scope(scope) is not _Scope.DELIVERABLE:
            return False
        carrier = cls._carrier(scope)
        if carrier is None or getattr(carrier, "library", None) is not None:
            return False
        if carrier.children:
            return False
        anim = getattr(carrier, "animation_data", None)
        if anim is not None and anim.action is not None:
            return False
        for key in carrier.keys():
            if key.startswith("_"):
                continue
            value = carrier.get(key)
            if not (isinstance(value, str) and not value):
                return False
        import bpy

        bpy.data.objects.remove(carrier, do_unlink=True)
        return True

    @classmethod
    def read(cls, scope: ptk.Scope, key: str) -> Optional[str]:
        """The string channel *key* in *scope*, or ``None`` when the carrier,
        the key or a value is absent.  A cleared key (stored as ``""``) reads
        as ``None``; a non-string property is not a channel.  A private key an
        unfolded file still holds in a pre-group location is read from there
        (and wins over the group: :meth:`_fold_legacy`)."""
        value = None
        if _Scope(scope) is _Scope.PRIVATE:
            # First: a pre-group source beside the group is the NEWER record
            # (see _fold_legacy).
            value = cls._legacy_value(key)
        if value is None:
            carrier = cls._carrier(scope)
            value = None if carrier is None else carrier.get(key)
        return value if isinstance(value, str) and value else None

    @classmethod
    def write(cls, scope: ptk.Scope, key: str, text: Optional[str]) -> Optional[str]:
        """Store *text* on *key* in *scope*.

        Creates the carrier on demand for a real *text*.  An empty *text*
        CLEARS: the key is set to ``""`` when it exists (matching mayatk, where
        the attr stays) and nothing is created otherwise.

        Returns:
            str | None: The carrier's name, or ``None`` when a clear had
            nothing to clear.

        Raises:
            WriteRefused: A deliverable write while a module's parented
                ``data_export`` holds the name (:meth:`_export_object`);
                nothing is written.
        """
        if not text and _Scope(scope) is _Scope.PRIVATE and cls._scene() is not None:
            # A private clear migrates an unfolded file first, as a write does
            # (the create path folds): clearing only the group would leave the
            # legacy copy for the next read to find.
            cls._fold_legacy()
        carrier = cls._carrier(scope, create=bool(text))
        if carrier is None:
            return None
        if text:
            carrier[key] = text
        elif key in carrier.keys():
            carrier[key] = ""
        else:
            return None
        return cls.name(scope)

    @classmethod
    def remove(cls, scope: ptk.Scope, key: str) -> bool:
        """Delete channel *key* from *scope*'s carrier outright -- the custom
        property itself, where :meth:`write` clears to ``""`` -- and say
        whether there was one (``ptk.SceneStoreBase.remove``, mirror of
        mayatk's): what ``migrate`` runs on a renamed or retired key, so no
        emptied old property is left behind. A private remove folds an
        unfolded file first, as a clear does, so no legacy copy is left for
        the next read to find."""
        if _Scope(scope) is _Scope.PRIVATE and cls._scene() is not None:
            cls._fold_legacy()
        carrier = cls._carrier(scope)
        if carrier is None or key not in carrier.keys():
            return False
        try:
            del carrier[key]
        except (KeyError, TypeError, AttributeError, RuntimeError):
            return super().remove(scope, key)  # a property Blender keeps: cleared
        return True

    @classmethod
    def values(cls, scope: ptk.Scope) -> Dict[str, Any]:
        """Every property on the carrier of *scope*, strings and otherwise,
        coerced to a JSON-serializable form; ``_``-prefixed internals (e.g.
        ``_RNA_UI``) are skipped.  The private scope of an unfolded file also
        reports its pre-group records (which win a clash, as in :meth:`read`)."""
        carrier = cls._carrier(scope)
        found = cls._object_values(carrier) if carrier is not None else {}
        if _Scope(scope) is _Scope.PRIVATE:
            found.update(cls._legacy_values())
        return found

    @classmethod
    def _object_values(cls, carrier) -> Dict[str, Any]:
        """*carrier*'s properties (an object or a property group), coerced by
        :meth:`_jsonable`, ``_``-prefixed internals skipped."""
        return {
            key: cls._jsonable(carrier.get(key))
            for key in carrier.keys()
            if not key.startswith("_")
        }

    @staticmethod
    def _jsonable(val):
        """A non-string Blender custom-property value in JSON-serializable
        form: ``IDPropertyArray`` -> list, ``IDPropertyGroup`` -> dict;
        scalars and strings pass through."""
        if hasattr(val, "to_dict"):
            return val.to_dict()
        if hasattr(val, "to_list"):
            return val.to_list()
        return val

    @classmethod
    def dump_export_nodes(cls, decode: bool = True) -> Dict[str, Dict[str, Any]]:
        """Every ``data_export`` carrier's channels (:meth:`get_export_nodes`),
        keyed by the object's full name -- ``data_export`` for the file's own,
        ``data_export [lib.blend]`` for a linked module's (mirror of mayatk's,
        which keys by long path).  ``dump``'s value rules; ``{}`` when there is
        no carrier.  Creates nothing.
        """
        return {
            obj.name_full: cls._dumped(cls._object_values(obj), decode)
            for obj in cls.get_export_nodes()
        }

    # ------------------------------------------------------------------
    # Crossings -- another file's records meeting this file's
    # ------------------------------------------------------------------

    #: The record owners (``ptk.SceneStoreBase.OWNERS``: what each hook means
    #: and when it runs), mirror of mayatk's table.  No bake-session owner: a
    #: Blender bake parks nothing beside its record (its references are names,
    #: which a crossing respells).
    #: The host whose registered record owners join :attr:`OWNERS`
    #: (``ptk.SceneStoreBase.owner_rows``).
    HOST = "blender"
    OWNERS: Dict[str, Tuple[str, str]] = {
        ptk.SceneRecords.SHOT_STORE.key: (
            "blendertk.anim_utils.shots._shots",
            "BlenderShotStore",
        ),
        ptk.SceneRecords.KEY_STASH.key: (
            "blendertk.anim_utils.key_stash._key_stash",
            "KeyStash",
        ),
        ptk.SceneRecords.EMISSIVE_REGISTRY.key: (
            "blendertk.mat_utils.emissive_groups",
            "EmissiveGroups",
        ),
        # Its own record, declared there (``RECORDS``).
        "substance_sent_mesh": (
            "blendertk.mat_utils.substance_bridge._substance_engine",
            "SubstanceEngine",
        ),
    }

    @classmethod
    def carriers_in(cls, library) -> Dict[ptk.Scope, "_Carrier"]:
        """The carriers a linked *library* brings, by scope, read while it is
        still linked (mirror of mayatk's ``carriers_in(namespace)``): its
        ``data_export`` Empty, and its private records -- the ``data_internal``
        group of its first scene holding one (no link reaches a scene
        property; :meth:`_library_scene_values`) plus a pre-group
        ``data_internal`` Empty it still carries, whose values win as in a
        fold.  What ``merge_carriers`` / ``discard_carriers`` settle once the
        library is local.  Leaves nothing behind."""
        import bpy

        found: Dict[ptk.Scope, _Carrier] = {}

        def linked(name):
            return [
                o for o in bpy.data.objects if o.library == library and o.name == name
            ]

        export = linked(cls.EXPORT)[:1]
        if export:
            found[_Scope.DELIVERABLE] = _Carrier(cls._object_values(export[0]), export)
        legacy = linked(cls.INTERNAL)[:1]
        private = cls._library_scene_values(library)
        if legacy:
            private.update(cls._object_values(legacy[0]))
        if private or legacy:
            found[_Scope.PRIVATE] = _Carrier(private, legacy)
        return found

    @classmethod
    def _library_scene_values(cls, library) -> Dict[str, Any]:
        """The ``data_internal`` group of *library*'s first scene that holds
        one, else ``{}``.  A scene is never linked with a library's
        collections, so its group is read by linking the scenes for the read
        -- and every datablock that read linked is removed again."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        path = bpy.path.abspath(library.filepath)
        if not os.path.isfile(path):
            return {}
        # The read links every scene's graph and unlinks it again -- a whole
        # assembly, for one property group.  A linked file cannot change under
        # us, so one read per (file, mtime) serves the decide / cancel / retry
        # round trips of a make-local.
        stamp = (path, os.path.getmtime(path))
        cached = cls._LIBRARY_SCENE_VALUES.get(stamp)
        if cached is not None:
            return dict(cached)
        before = {id_.session_uid for id_ in CoreUtils.all_ids()}
        with bpy.data.libraries.load(path, link=True) as (source, target):
            target.scenes = list(source.scenes)
        try:
            values: Dict[str, Any] = {}
            for scene in target.scenes:
                group = scene.get(cls.INTERNAL) if scene is not None else None
                if group is not None and group.keys():
                    values = cls._object_values(group)
                    break
            cls._LIBRARY_SCENE_VALUES[stamp] = dict(values)
            return values
        finally:
            fresh = [
                id_ for id_ in CoreUtils.all_ids() if id_.session_uid not in before
            ]
            if fresh:
                bpy.data.batch_remove(fresh)

    @classmethod
    def _drop_legacy_carrier(cls, carriers: Mapping[Any, "_Carrier"]) -> None:
        """Remove the pre-group ``data_internal`` Empty *carriers* hold, once
        its library is local -- its values were read while linked.  Left
        under its canonical name, the next private write would fold it into
        this file's records (:meth:`_fold_legacy`), silently REPLACING this
        file's values with the library's."""
        import bpy

        carrier = (carriers or {}).get(_Scope.PRIVATE)
        for obj in list(getattr(carrier, "objects", ())):
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except ReferenceError:
                pass
        if carrier is not None:
            carrier.objects = []

    @staticmethod
    def library_renames(before) -> Any:
        """``rename(name)`` for a library made local: *before* is
        ``[(datablock, name while linked), ...]`` for its objects and actions,
        and each one the move renamed (Blender's ``.001`` clash suffix) maps
        to its name now.  A ``|``-joined key maps through its first field --
        the shot ledger's ``action|slot|data_path|index`` through its action
        (a format-1 ``object|data_path|index`` through its object).  A name
        the move did not treat alike for every datablock holding it -- an
        object kept it while an action became ``.001`` -- is ambiguous and
        left alone: a record names no type."""
        renamed: Dict[str, set] = {}
        kept: set = set()
        for datablock, old in before:
            try:
                new = datablock.name
            except ReferenceError:
                continue
            if new == old:
                kept.add(old)
            else:
                renamed.setdefault(old, set()).add(new)
        table = {
            old: next(iter(news))
            for old, news in renamed.items()
            if len(news) == 1 and old not in kept
        }

        def rename(name: str) -> Optional[str]:
            hit = table.get(name)
            if hit:
                return hit
            head, sep, tail = str(name).partition("|")
            hit = table.get(head) if sep else None
            return f"{hit}|{tail}" if hit else None

        return rename

    # -- the carrier hooks of ``ptk.SceneStoreBase``'s crossings --------------

    @classmethod
    def _live_carriers(
        cls, carriers: Mapping[Any, "_Carrier"]
    ) -> Dict[ptk.Scope, "_Carrier"]:
        return {_Scope(s): c for s, c in (carriers or {}).items() if c is not None}

    @classmethod
    def _foreign_carriers(cls, carriers) -> Dict[ptk.Scope, "_Carrier"]:
        """:meth:`_live_carriers` less a ``data_export`` the move made this
        file's own (it had none, and the library's sat at its root): adopted,
        not merged.  A private carrier is never this file's -- that is the
        scene group, which no library brings.

        A made-local carrier parented under a group is a module's own, never
        this file's (``ptk.SceneStoreBase.is_scene_carrier``, as
        :meth:`_export_object` takes it): it is merged like any other, so it
        gives up the name the scene's root-level carrier is written under
        (Blender's names are unique) and is removed after, said in the log --
        the import that renames a module's carrier which a refused write
        names as the fix."""
        live = cls._live_carriers(carriers)
        own = cls._local_object(cls.EXPORT)
        if own is not None and not cls.is_scene_carrier(
            own.name, root_level=own.parent is None
        ):
            if any(o == own for carrier in live.values() for o in carrier.objects):
                parent = own.parent.name
                own.name = f"{cls.EXPORT}_merging"
                logger.warning(
                    "The %s under %r is a module's own carrier: its records merge "
                    "into this file's root-level %s, and it is removed.",
                    cls.EXPORT,
                    parent,
                    cls.EXPORT,
                )
            own = None
        return {
            scope: carrier
            for scope, carrier in live.items()
            if not (own is not None and any(o == own for o in carrier.objects))
        }

    @classmethod
    def _leftover_carriers(cls) -> Dict[str, Tuple[ptk.Scope, "_Carrier"]]:
        """Every local Empty named as a copy of the ``data_export`` carrier
        beside this file's own -- what a plain append numbered
        (``data_export.001``) -- by name (mirror of mayatk's). A copy is told
        by its name AND its shape, an Empty (no object data), as
        :meth:`_export_object` makes the carrier: a user's mesh named like one
        is never offered. A linked or library-overridden one is its
        library's, and stays; so does one parenting other objects, which are
        not a migration's to delete. The private carrier is the scene's
        group, which no append brings."""
        import bpy

        found: Dict[str, Tuple[ptk.Scope, _Carrier]] = {}
        for obj in bpy.data.objects:
            if (
                obj.name == cls.EXPORT
                or obj.type != "EMPTY"
                or obj.data is not None
                or obj.library is not None
                or obj.override_library is not None
                or not cls.is_carrier(obj.name)
            ):
                continue
            if obj.children:
                logger.warning(
                    "%s: a carrier an import left parents other objects; "
                    "left as it is.",
                    obj.name,
                )
                continue
            found[obj.name] = (
                _Scope.DELIVERABLE,
                _Carrier(cls._object_values(obj), [obj]),
            )
        return found

    @classmethod
    def _carrier_values(cls, carrier: "_Carrier") -> Dict[str, Any]:
        return dict(carrier.values)

    @classmethod
    def _carry_attributes(cls, carrier: "_Carrier", scope: ptk.Scope, ctx) -> None:
        """Copy the other ``data_export``'s non-record custom properties -- an
        emissive group's weight -- to this file's carrier when it has none of
        that name; one this file has stays its own, and a keyed one's curve
        does not move (both noted)."""
        if _Scope(scope) is not _Scope.DELIVERABLE:
            return
        props = {
            k: v
            for k, v in carrier.values.items()
            if not isinstance(v, str) and v is not None
        }
        if not props:
            return
        target = cls._export_object(create=True)
        for key, value in props.items():
            if key in target.keys():
                ctx.note(
                    f"{cls.EXPORT}.{key}: this file's own was kept; the other "
                    "file's was not moved."
                )
                continue
            target[key] = value
            if any(cls._keyed(obj, key) for obj in carrier.objects):
                ctx.note(f"{cls.EXPORT}.{key}: its value moved; its animation did not.")

    @staticmethod
    def _keyed(obj, key: str) -> bool:
        """Whether *obj* animates its custom property *key*."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        path = f'["{key}"]'
        try:
            return any(fc.data_path == path for fc in AnimUtils.get_fcurves([obj]))
        except ReferenceError:
            return False

    @classmethod
    def _rederive(cls, specs, ctx) -> None:
        """Produce *specs* again from the merged file (authoring context,
        ``FbxUtils.publish``); mirror of mayatk's."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        try:
            FbxUtils.publish(
                FbxUtils.export_context(mode=ptk.ExportContext.AUTHORING), only=specs
            )
        except Exception as error:  # noqa: BLE001 - the merge stands without them
            logger.warning("Deliverable records not re-derived.", exc_info=True)
            ctx.note(f"Deliverable records were not produced again ({error}).")

    @classmethod
    def _delete_carrier(cls, carrier: "_Carrier") -> None:
        """Remove the objects that held another file's records."""
        import bpy

        for obj in carrier.objects:
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except ReferenceError:
                continue

    @classmethod
    def _drop_carrier_channels(cls, carrier: "_Carrier", keys) -> None:
        """Remove the custom properties *keys* from the objects that hold
        another file's records -- what a merge brought in -- so they hold only
        the records that did not merge; a scene group's stay its library's
        (mirror of mayatk's)."""
        for key in keys:
            carrier.values.pop(key, None)
            for obj in carrier.objects:
                try:
                    if key in obj.keys():
                        del obj[key]
                except ReferenceError:
                    continue

    # ------------------------------------------------------------------
    # Project-relative paths (mirror of mayatk's)
    # ------------------------------------------------------------------

    @classmethod
    def scene_path(cls) -> str:
        """The open .blend, ``""`` while unsaved -- what the store's project
        root and writer stamp (``ptk.SceneStoreBase.project_root`` /
        ``writer_stamp`` / ``written_here``) derive from: the project the
        .blend lives in, never a session pin, which any other file may have
        set (mirror of mayatk's)."""
        import bpy

        return bpy.data.filepath

    # ------------------------------------------------------------------
    # The open file's project (mirror of mayatk's)
    # ------------------------------------------------------------------

    @classmethod
    def _session_pin(cls) -> Optional[str]:
        """The session's workspace pin when it is a folder, else ``None``."""
        pin = cls._session_root
        return pin if pin and os.path.isdir(pin) else None

    @classmethod
    def set_scene_source(
        cls, scene: str, source: Optional[str] = None
    ) -> Optional[str]:
        """Record that the file *scene* stands in for the scene *source*; ``None``
        forgets it.

        A foreign scene the Reference Manager opens as new is a scratch copy in
        temp (``ptk.ScratchTwins``), but the work in it belongs to its source's
        project: :meth:`scene_project_root` resolves such a file as its source.
        Held for the session, like the workspace pin. A recorded stand-in also
        gets its save redirected out of temp (:meth:`twin_save_target`).
        Mirror of mayatk's.

        Parameters:
            scene: The file opened in place of *source*.
            source: The scene it stands in for; ``None`` forgets *scene*.

        Returns:
            The recorded source (absolute), or ``None``.
        """
        recorded = cls._record_scene_source(scene, source)
        if recorded:
            cls._arm_twin_save()
        return recorded

    @classmethod
    def _record_scene_source(
        cls, scene: str, source: Optional[str] = None
    ) -> Optional[str]:
        """The record alone (:meth:`set_scene_source` arms the save as well)."""
        if not scene:
            return None
        key = os.path.normcase(os.path.abspath(scene))
        if not source:
            cls._scene_sources.pop(key, None)
            return None
        cls._scene_sources[key] = os.path.abspath(source)
        return cls._scene_sources[key]

    @classmethod
    def scene_source(cls, scene: Optional[str] = None) -> Optional[str]:
        """The scene the file *scene* (default: the open .blend) stands in for
        (:meth:`set_scene_source`), or ``None``. Mirror of mayatk's."""
        if scene is None:
            try:
                scene = cls.scene_path()
            except ImportError:  # headless .venv -- no bpy, no open file
                scene = ""
        if not scene:
            return None
        return cls._scene_sources.get(os.path.normcase(os.path.abspath(scene)))

    @classmethod
    def twin_save_target(cls, scene: Optional[str] = None) -> Optional[str]:
        """Where a save of the stand-in *scene* (default: the open .blend) lands
        instead of temp, or ``None`` when it saves where it is.

        A file opened in place of a source (:meth:`set_scene_source`) that lives
        in the temp root is a scratch twin: saved as it is, real work would sit
        in a folder the age sweep reclaims. Its first save is re-saved into the
        source's project scenes folder under the twin's own name
        (``<stem>_<ext>.blend``: what it was converted from), never over a file
        already there. Mirror of mayatk's.

        Parameters:
            scene: The stand-in file.

        Returns:
            The path to save to, or ``None``.
        """
        if scene is None:
            try:
                scene = cls.scene_path()
            except ImportError:  # headless .venv -- no bpy, no open file
                scene = ""
        source = cls.scene_source(scene) if scene else None
        if not source or not ptk.TempArtifacts.contains(scene):
            return None
        ws = ptk.Workspace.for_scene(source, session_root=cls._session_pin())
        if ws is None:
            return None
        folder = ws.scene_dir
        stem, ext = os.path.splitext(os.path.basename(scene))
        try:
            taken = os.listdir(folder)
        except OSError:
            taken = []
        return ptk.FileUtils.unique_path(folder, stem, ext, claims=taken)

    @classmethod
    def _redirect_twin_save(cls, filepath=None, *_args) -> Optional[str]:
        """The ``save_post`` hook: a save of a scratch twin is saved again as its
        :meth:`twin_save_target` (Blender cannot retarget a save before it
        happens), and the copy in temp is removed -- the work is in the project
        now. A Save Copy (*filepath*, the file written, is not the open one:
        SmartBake's backup) is left alone. Returns the new path."""
        import bpy

        twin = bpy.data.filepath
        if filepath and (
            not twin
            or os.path.normcase(os.path.abspath(filepath))
            != os.path.normcase(os.path.abspath(twin))
        ):
            return None  # a copy: the open file is still the twin
        target = cls.twin_save_target(twin)
        if not target:
            return None
        key = os.path.normcase(os.path.abspath(twin))
        # Forgotten first: the re-save below fires this hook again.
        source = cls._scene_sources.pop(key, None)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            result = bpy.ops.wm.save_as_mainfile(filepath=target, check_existing=False)
            if "FINISHED" not in result or not os.path.isfile(target):
                raise RuntimeError(f"the save returned {sorted(result)}")
        except Exception as e:  # noqa: BLE001 - the save itself already landed
            if source is not None:
                # Restored directly (set_scene_source would re-arm the hook
                # list this handler is being called from): the next save
                # tries again.
                cls._scene_sources[key] = source
            print(f"Could not save into the project ({e}); the work is in {twin}")
            return None
        # Linked while the twin sat in temp, a project file on another drive
        # than temp stayed absolute (no relative path crosses drives): in the
        # project now, its project files go relative.
        try:
            if cls._relativize_project_paths(target):
                bpy.ops.wm.save_mainfile()
        except Exception as e:  # noqa: BLE001 - the work is saved already
            print(f"Saved {target}, but its project paths stay absolute: {e}")
        try:
            os.remove(twin)
        except OSError:
            pass
        print(f"Saved into the project instead of the temp copy: {target}")
        return target

    @staticmethod
    def _blend_relpath(path: str) -> str:
        """*path* as the open file stores it: ``//``-relative, or *path*
        unchanged while the file is unsaved or when no relative path reaches it
        (another drive)."""
        import bpy

        if not bpy.data.filepath:
            return path
        try:
            return bpy.path.relpath(path)
        except ValueError:  # another drive (Windows)
            return path

    @classmethod
    def _relativize_project_paths(cls, scene: str) -> int:
        """Re-spell the open file's library and cache-file paths that are
        absolute and lie in *scene*'s project ``//``-relative; return how many
        changed."""
        import bpy

        ws = ptk.Workspace.for_scene(scene)
        if ws is None:
            return 0
        changed = 0
        for block in (*bpy.data.libraries, *bpy.data.cache_files):
            stored = block.filepath
            if not stored or stored.startswith("//"):
                continue
            if not ptk.FileUtils.is_under(os.path.abspath(stored), ws.root):
                continue
            rel = cls._blend_relpath(stored)
            if rel != stored:
                block.filepath = rel
                changed += 1
        return changed

    @staticmethod
    def _arm_twin_save() -> None:
        """Install the ``save_post`` hook (:meth:`_redirect_twin_save`) once a
        session; found by name, so a module reload replaces rather than adds."""
        try:
            import bpy
        except ImportError:  # headless .venv -- no bpy
            return
        handlers = bpy.app.handlers.save_post
        for handler in list(handlers):
            if getattr(handler, "__name__", "") == "_btk_twin_save_post":
                handlers.remove(handler)

        @bpy.app.handlers.persistent
        def _btk_twin_save_post(*args):
            DataNodes._redirect_twin_save(*args)

        handlers.append(_btk_twin_save_post)

    @classmethod
    def scene_project_root(cls) -> Optional[str]:
        """The project the open file's files belong to; ``None`` without one.

        ``ptk.Workspace.for_scene`` -- the one rule both DCCs share: the file's
        nearest ``workspace.mel`` (even under a broader or narrower pin: a pin
        on a folder of several projects must not open the others' folders, and
        a project's own marker names it more exactly than a pin), else the
        session pin (``EnvUtils.set_current_workspace``) when it holds the
        file, else the .blend's own folder; while the file is unsaved, the pin.
        A file opened in place of a source scene (:meth:`scene_source`, the
        Reference Manager's open-as-new scratch in temp) is resolved as its
        source. The boundary a tool keeps when it writes, renames or retires
        files (a lightmap bake, a scene bake). Unlike :meth:`project_root`
        (the saved file's own project, which its path records are spelled
        from), the session pin counts. Mirror of mayatk's.
        """
        scene = cls.scene_path()
        ws = ptk.Workspace.for_scene(
            cls.scene_source(scene) or scene, session_root=cls._session_pin()
        )
        return ws.root if ws is not None else None

    @classmethod
    def scene_workspace(cls) -> Optional["ptk.Workspace"]:
        """The open file's project (:meth:`scene_project_root`) as a
        ``ptk.Workspace``, or ``None`` without one.

        Where every permanent file a tool writes for this file resolves its
        folder (``.cache_dir(kind)``, ``.source_images_dir``, ``.images_dir()``):
        the file's project, never a temp folder. Mirror of mayatk's.
        """
        root = cls.scene_project_root()
        return ptk.Workspace.load(root) if root else None

    @classmethod
    def scene_source_images_dir(cls, subfolder: str = "", create: bool = False) -> str:
        """Where a tool's generated maps for the open file go by default.

        The file project's texture folder (its ``sourceImages`` rule,
        ``ptk.Workspace.source_images_dir``) plus *subfolder* -- one per output
        kind (``"baked"``, ``"uv_transfer"``) -- the same folder in both DCCs.
        Mirror of mayatk's.

        Parameters:
            subfolder: A folder under the texture folder; ``""`` for the
                folder itself.
            create: Create the folder.

        Returns:
            The folder (absolute), or ``""`` when the file has no project (an
            unsaved file with no workspace set).
        """
        ws = cls.scene_workspace()
        if ws is None:
            return ""
        folder = os.path.normpath(os.path.join(ws.source_images_dir, subfolder))
        if create:
            os.makedirs(folder, exist_ok=True)
        return folder

    @classmethod
    def writer_stamp_of(cls, scene_path: Optional[str]) -> str:
        """The base's stamp (``ptk.SceneStoreBase.writer_stamp_of``), except a
        UNC share keeps its leading backslashes: a forward-slash ``//`` reads
        as Blender's own file-relative prefix."""
        stamp = super().writer_stamp_of(scene_path)
        return (
            ptk.FileUtils.format_path(scene_path) if stamp.startswith("//") else stamp
        )

    @classmethod
    def install_path_rebase(cls) -> bool:
        """Keep the path records spelled from the project of whichever file
        is written (mirror of mayatk's; :meth:`respell_for_write`): just
        before a save they are re-spelled from the project of the file open
        now to the project of the file being written (``save_pre`` gets the
        target while ``bpy.data.filepath`` is still the old one), and a
        file's FIRST save stamps every writer stamp still ``""`` with the
        file written (``ptk.SceneRecords.stamp_unsaved``) -- else whatever
        was baked before it was nobody's once saved -- and every save gives
        each stamp naming a file that is gone (a rename) to the file saved
        from, or the one written (``ptk.SceneRecords.adopt_gone_stamps``).
        A Save COPY, and a save
        that fails, leave the open file where it was, so ``save_post`` /
        ``save_post_fail`` put its records back exactly. Blender cannot tell
        a Save Copy from a Save As before the write (``save_pre`` gets the
        same arguments; measured 5.1), so an UNSAVED file's copy is stamped
        as its own writer, unlike mayatk's exports. A plain save normalizes.
        After it, the files written for the file since its last save go home
        through the tools' hooks (``ptk.PendingFiles.saving``); a
        loaded file -- opened, reverted, File > New -- drops them, and its
        records move to their current keys (``load_post``,
        :meth:`_after_load`).

        Persistent handlers (they survive a file load), idempotent and
        reload-proof: a reinstall first removes any copy of them by name.
        The UI handler installs them at its runtime init point
        (``BlenderUiHandler``); any other session -- ``blender --background``
        -- at its first touch of the private carrier
        (:meth:`ensure_path_rebase`); never on import.
        """
        import bpy

        cls.remove_path_rebase()
        handlers = bpy.app.handlers
        handlers.save_pre.append(handlers.persistent(cls._rebase_before_save))
        for handler_list in cls._restore_handler_lists():
            handler_list.append(handlers.persistent(cls._restore_after_copy))
        handlers.load_post.append(handlers.persistent(cls._after_load))
        return True

    @classmethod
    def ensure_path_rebase(cls) -> bool:
        """:meth:`install_path_rebase` unless a copy of it already is: what
        the private carrier's first touch calls (:meth:`_carrier`), so a
        ``blender --background`` session that reads or writes a record keeps
        the path records spelled for where its saves go (mirror of mayatk's).
        """
        try:
            import bpy
        except ImportError:
            return False
        if any(cls._is_rebase_handler(fn) for fn in bpy.app.handlers.save_pre):
            return True
        return cls.install_path_rebase()

    @staticmethod
    def _is_rebase_handler(fn) -> bool:
        """Whether *fn* is a copy of the re-base hook's ``save_pre`` handler."""
        return getattr(fn, "__name__", "") == "_rebase_before_save" and (
            "DataNodes" in getattr(fn, "__qualname__", "")
        )

    @staticmethod
    def _restore_handler_lists() -> list:
        """``save_post``, and ``save_post_fail`` where this Blender has it."""
        import bpy

        handlers = bpy.app.handlers
        failed = getattr(handlers, "save_post_fail", None)
        return [handlers.save_post] + ([failed] if failed is not None else [])

    @classmethod
    def remove_path_rebase(cls) -> None:
        """Remove the re-base handlers -- any module copy's, matched by name."""
        import bpy

        # ``_discard_pending`` was the load handler before ``_after_load``: an
        # older module copy's is removed too.
        names = {
            "_rebase_before_save",
            "_restore_after_copy",
            "_after_load",
            "_discard_pending",
        }
        for handler_list in [
            bpy.app.handlers.save_pre,
            bpy.app.handlers.load_post,
            *cls._restore_handler_lists(),
        ]:
            for fn in list(handler_list):
                if getattr(fn, "__name__", "") in names and "DataNodes" in getattr(
                    fn, "__qualname__", ""
                ):
                    handler_list.remove(fn)

    @staticmethod
    def _rebase_before_save(filepath=None, *_args) -> None:
        """Ready the path records for the file about to be written
        (:meth:`respell_for_write`) -- re-spelled for its project, and on the
        file's first save (``bpy.data.filepath`` still empty) every ``""``
        writer stamp given the file written -- and hold them as they were
        until ``save_post`` says whether the open file moved. Never raises: a
        record left spelled from the old project must not cost the save."""
        import bpy

        DataNodes._PENDING = None
        DataNodes._HELD_RETIRING = []
        try:
            target = filepath or bpy.data.filepath
            if not target:
                return  # the startup file
            old_base = DataNodes.project_root()
            snapshot = DataNodes.respell_for_write(
                target,
                old_base,
                first_save=not bpy.data.filepath,
                saved_from=bpy.data.filepath,
            )
            # Then the files written for the file since its last save go home
            # (ptk.PendingFiles), their records spelled for the target's
            # project. After the re-spelling, not before: a Save As stamps
            # them with the target, which does not exist yet, and the
            # re-spelling hands a stamp naming a missing file back to the file
            # saved from (adopt_gone_stamps; mirror of mayatk's order). A
            # target other than the open file is a Save As -- or a Save Copy,
            # which save_pre cannot tell apart (measured 5.1): both commit as a
            # fork, which writes over no file the open one reads.
            before = DataNodes.path_records()
            ptk.PendingFiles.session().saving(target, saved_from=bpy.data.filepath)
            after = DataNodes.path_records()
            if after != before:
                # A Save Copy hands the open file back its records as they were
                # (save_post) -- but its maps are home now and their session
                # copies gone: the records the commit changed go back as it
                # left them, spelled from the open file's project.
                new_base = DataNodes.project_root_of(target)
                spelled = after
                if new_base and old_base and new_base != old_base:
                    DataNodes.rebase_paths(new_base, old_base)
                    spelled = DataNodes.path_records()
                    DataNodes.rebase_paths(old_base, new_base)
                snapshot = dict(snapshot)
                snapshot.update(
                    {k: spelled[k] for k in after if after.get(k) != before.get(k)}
                )
            DataNodes._PENDING = snapshot
        except Exception:  # noqa: BLE001 - a save never fails on this
            logger.warning(
                "Scene-record paths were not re-spelled for the save.", exc_info=True
            )

    @staticmethod
    def _after_load(*_args) -> None:
        """A file was loaded -- opened, reverted, or File > New's startup file:
        drop the files the file closed unsaved was reading from the session
        (:meth:`_discard_pending`), then bring its records to the current keys
        (``migrate``), so what reads them before any export -- a panel, a
        preview push -- finds them where the declarations say (mirror of
        mayatk's ``_after_open``). ``load_post`` allows data edits, and the
        move leaves the file unmodified (``bpy.data.is_dirty``; measured 5.1,
        background).
        Never raises: a record left under an old key is moved by the next
        export's commit, and must not cost the load."""
        DataNodes._discard_pending()
        try:
            DataNodes.migrate()
        except Exception:  # noqa: BLE001 -- see above
            logger.debug("Scene records not migrated on load.", exc_info=True)

    @staticmethod
    def _discard_pending() -> None:
        """Drop the files the file closed unsaved was reading from the session
        (``ptk.PendingFiles.discard``; mirror of mayatk's). Never raises: a
        load never fails on this."""
        try:
            ptk.PendingFiles.session().discard()
        except Exception:  # noqa: BLE001 -- see above
            logger.warning("Pending files were not discarded.", exc_info=True)

    @staticmethod
    def _restore_after_copy(filepath=None, *_args) -> None:
        """After a Save Copy, or a save that failed, the open file is still the
        one it was -- unsaved, perhaps: its path records back exactly as
        ``save_pre`` found them (:meth:`restore_path_records`) -- and the
        files it had waiting to be set aside at its next save, which the
        fork's commit held (:attr:`_HELD_RETIRING`), back in the session."""
        import bpy

        pending, DataNodes._PENDING = DataNodes._PENDING, None
        held, DataNodes._HELD_RETIRING = DataNodes._HELD_RETIRING, []
        try:
            current = bpy.data.filepath
            if not filepath or (
                current
                and os.path.normcase(os.path.abspath(filepath))
                == os.path.normcase(os.path.abspath(current))
            ):
                return  # the open file is the one written
            if pending is not None:
                DataNodes.restore_path_records(pending)
            if held:
                ptk.PendingFiles.session().retire(held)
        except Exception:  # noqa: BLE001 - a save never fails on this
            logger.warning(
                "Scene-record paths were not restored after a copy.", exc_info=True
            )


class _Carrier:
    """Another file's carrier as a crossing holds it: the *values* it held,
    read while its library was still linked, and the *objects* that held them
    -- local now, removed when the carrier is settled (none for a scene
    group, which no link brings)."""

    __slots__ = ("values", "objects")

    def __init__(self, values: Mapping[str, Any], objects=()):
        self.values = dict(values)
        self.objects = list(objects)
