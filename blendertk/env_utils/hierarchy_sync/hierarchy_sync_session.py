# !/usr/bin/python
# coding=utf-8
"""Hierarchy Sync's Blender half: the reference a diff runs against, held in the
scene, and every scene operation the Hierarchy Sync panel performs -- mirror of
mayatk's ``env_utils.hierarchy_sync.hierarchy_sync_session``.

The panel is tentacle's shared tool (``slots/tools/hierarchy_sync.py``), one
class for both hosts: it holds a :class:`HierarchySyncSession`
(``btk.HierarchySyncSession``) and calls only this API, the calls mayatk's
``HierarchySyncSession`` answers for Maya. What a session keeps, reports and
repairs, and in what order, is pythontk's
(``core_utils/hierarchy_utils/hierarchy_sync_session.py``), over
:class:`BlenderHierarchySyncHost`. Blender has no namespaces: the reference is
linked as a **library** (``EnvUtils.link_blend_file``) into its own collection,
excluded from the view layer -- an ``.fbx`` or a Maya scene is converted to a
throwaway ``.blend`` first (``HierarchySync.stage_reference_blend``) -- and kept
until it is released. A tree node is the ``bpy`` object itself.

``import bpy`` is deferred into the call bodies: the panel opens (and this
class is built) without a running Blender, where every scene query answers
empty.
"""

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.hierarchy_sync._hierarchy_sync import (
    HierarchySync,
    ObjectSwapper,
)


class _LinkedReference(NamedTuple):
    """A reference linked as a library."""

    library: Any
    #: The throwaway ``.blend`` another format was converted to, or ``None``.
    temp_blend: Optional[str]
    #: The handler that watches saves for the sake of that file, or ``None``.
    on_save: Optional[Callable[..., None]] = None


class BlenderHierarchySyncHost(ptk.LoggingMixin):
    """What a Hierarchy Sync session asks of Blender
    (:class:`pythontk.HierarchySyncHost`)."""

    #: The local collection the linked reference objects live in: excluded from
    #: the view layer, so the reference never clutters the outliner or the
    #: viewport -- the Blender analog of Maya's reference namespace.
    REFERENCE_SANDBOX_COLLECTION = "__hierarchy_sync_reference__"
    #: What shows a datablock and has no need of it.
    _WINDOW_TYPES = ("SCREEN", "WINDOWMANAGER", "WORKSPACE")

    def loggers(self) -> list:
        return [self.logger, HierarchySync.logger, ObjectSwapper.logger]

    # ------------------------------------------------------------------ reference
    def load_reference(
        self, path: str, progress: Optional[Callable[..., Optional[bool]]] = None
    ) -> Optional[_LinkedReference]:
        """Link *path* as a library, converted to a ``.blend`` first when it is
        another format (its throwaway file goes on release). One that cannot
        serve leaves nothing linked. *progress* is told nothing."""
        from blendertk.env_utils._env_utils import EnvUtils

        blend_path, temp_blend = HierarchySync.stage_reference_blend(
            str(Path(path).resolve()), self.logger
        )
        if not blend_path:
            return None

        def _abort(msg, linked=None):
            self.logger.error(msg)
            self.release_reference(_LinkedReference(linked, temp_blend))
            return None

        wrapper = self._ensure_reference_sandbox_collection()
        try:
            count = EnvUtils.link_blend_file(
                blend_path, link=True, instance=False, target_collection=wrapper
            )
        except (OSError, ValueError) as e:  # not a .blend, or the open file itself
            return _abort(f"Failed to link reference file: {e}")
        # Linking can register a fresh (included) layer collection for the
        # wrapper: exclude it again so the linked objects stay out of view.
        self._exclude_layer_collection(wrapper)
        lib = next(
            (
                r["library"]
                for r in EnvUtils.list_libraries()
                if r["abspath"]
                and os.path.normpath(r["abspath"]).lower()
                == os.path.normpath(blend_path).lower()
            ),
            None,
        )
        if not count:
            return _abort("Failed to link reference file or no objects found", lib)
        if lib is None:
            return _abort(
                "Linked the reference file but could not locate its library record"
            )

        reference = _LinkedReference(lib, temp_blend)
        objects = self.reference_nodes(reference)
        if not objects:
            return _abort("Reference file contains no objects", lib)
        self.logger.result(f"Linked {len(objects)} object(s) from reference")
        if temp_blend:
            reference = reference._replace(on_save=self._watch_saves(lib))
        return reference

    def reference_nodes(self, reference: _LinkedReference) -> list:
        """The objects that came from the library."""
        import bpy

        try:
            reference.library.name  # touch: a removed library raises here
        except ReferenceError:
            return []
        return [o for o in bpy.data.objects if o.library == reference.library]

    def release_reference(self, reference: Optional[_LinkedReference]) -> None:
        """Remove the sandbox collection, then what the scene does not use of the
        library itself (and the ``.blend`` a reference of another format was
        converted to)."""
        # Held or not: never leave a stale one from a prior session.
        self._remove_reference_sandbox_collection()
        if reference is None:
            return
        self._unwatch_saves(reference)
        try:
            self._remove_unused(reference)
        except Exception as e:  # a library removed since raises too
            self.logger.debug(f"Cached reference cleanup failed: {e}")
        self._remove_temp_blend(reference.temp_blend)

    def _remove_unused(self, reference: _LinkedReference) -> None:
        """Remove the library, unless the scene uses something of it: a link of
        its own, a material put on an object. That alone stays then."""
        import bpy
        from blendertk.env_utils._env_utils import EnvUtils

        library = reference.library
        if library is None:
            return
        if reference.temp_blend:
            self._make_own(library)
        used = self._used(library)
        if not used:
            EnvUtils.remove_library(library)
            return
        bpy.data.batch_remove(set(library.users_id) - set(used))
        users = sorted({user.name for by in used.values() for user in by})
        self.logger.info(f"Kept {library.name} linked: {', '.join(users)} use it")

    def _make_own(self, library) -> None:
        """Make local what the scene uses of *library*, whose file is not there
        to stay."""
        tried: set = set()
        while True:
            # One made local uses in turn what it is made with.
            new = [b for b, by in self._used(library).items() if by and b not in tried]
            if not new:
                return
            names = ", ".join(sorted(block.name for block in new))
            self.logger.info(f"Kept what the scene uses of the reference: {names}")
            for block in new:
                tried.add(block)
                block.make_local()

    def _used(self, library) -> Dict[Any, set]:
        """What the file uses of *library*, the sandbox collection's hold on it
        left out: each datablock, with what uses it that is not the library's
        (empty for one used through another alone)."""
        import bpy

        sandbox = bpy.data.collections.get(self.REFERENCE_SANDBOX_COLLECTION)
        uses: Dict[Any, set] = {}
        used: Dict[Any, set] = {}
        for block, users in bpy.data.user_map(subset=set(library.users_id)).items():
            for user in users:
                uses.setdefault(user, set()).add(block)
                if (
                    user.library != library
                    and user != sandbox
                    and user.id_type not in self._WINDOW_TYPES
                ):
                    used.setdefault(block, set()).add(user)
        pending = list(used)
        while pending:
            for block in uses.get(pending.pop(), ()):
                if block not in used:
                    used[block] = set()
                    pending.append(block)
        return used

    def _watch_saves(self, library) -> Callable[..., None]:
        """Have each save make local first what the scene uses of *library*, a
        throwaway ``.blend``: a file must not link to it."""
        import bpy

        def on_save(*_):
            try:
                self._make_own(library)
            except ReferenceError:
                pass  # the library is gone

        bpy.app.handlers.save_pre.append(on_save)
        return on_save

    @staticmethod
    def _unwatch_saves(reference: _LinkedReference) -> None:
        """End :meth:`_watch_saves`; the next scene did, if one was opened."""
        if reference.on_save is None:
            return
        import bpy

        if reference.on_save in bpy.app.handlers.save_pre:
            bpy.app.handlers.save_pre.remove(reference.on_save)

    def _remove_temp_blend(self, path: Optional[str]) -> None:
        """Delete the throwaway ``.blend`` a reference was converted to, if any."""
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                self.logger.debug(f"Temp reference .blend cleanup failed: {e}")

    def _ensure_reference_sandbox_collection(self):
        """Create (or reuse) the hidden collection that holds the linked reference.

        Linked into the scene so its objects have a real user (surviving orphan
        cleanup), but excluded from the window's view layer, and runtime data: a
        save, whoever's, writes neither it nor the library linked for it.
        """
        import bpy

        scene_coll = bpy.context.scene.collection
        wrapper = bpy.data.collections.get(self.REFERENCE_SANDBOX_COLLECTION)
        if wrapper is None:
            wrapper = bpy.data.collections.new(self.REFERENCE_SANDBOX_COLLECTION)
        wrapper.is_runtime_data = True
        if scene_coll.children.get(wrapper.name) is None:
            scene_coll.children.link(wrapper)
        self._exclude_layer_collection(wrapper)
        return wrapper

    def _remove_reference_sandbox_collection(self) -> None:
        """Delete the sandbox collection (its linked objects left with the library)."""
        try:
            import bpy
        except ImportError:
            return
        wrapper = bpy.data.collections.get(self.REFERENCE_SANDBOX_COLLECTION)
        if wrapper is not None:
            try:
                bpy.data.collections.remove(wrapper)
                # Until a layer is brought up to date, 5.2+ counts it a user of what it held.
                for layer in bpy.context.scene.view_layers:
                    layer.update()
            except Exception as e:
                self.logger.debug(f"Reference sandbox collection cleanup failed: {e}")

    @staticmethod
    def _exclude_layer_collection(collection) -> None:
        """Exclude *collection* from the window's view layer (the one the
        outliner shows; windowless, ``context.view_layer`` is the scene's default)."""
        held = CoreUtils.layer_collection(collection)
        if held is not None:
            held.exclude = True

    def scene_nodes(self, reference: Optional[_LinkedReference]) -> list:
        """The scene's local objects (a linked one is a reference's, held or not)."""
        try:
            import bpy
        except ImportError:
            return []
        all_objects = list(bpy.context.scene.objects)
        local = [o for o in all_objects if o.library is None]
        if len(local) != len(all_objects):
            self.logger.debug(
                f"Left {len(all_objects) - len(local)} reference-library object(s) "
                "out of the current scene"
            )
        return local

    # ------------------------------------------------------------------ analysis
    def compare(
        self,
        reference: _LinkedReference,
        fuzzy_matching: bool,
        dry_run: bool,
        **filters: bool,
    ) -> Tuple[HierarchySync, Dict[str, Any]]:
        """Diff the scene's local objects against the library's."""
        engine = HierarchySync(fuzzy_matching=fuzzy_matching, dry_run=dry_run)
        return engine, engine.analyze_hierarchies(
            self.scene_nodes(reference), self.reference_nodes(reference), **filters
        )

    # ------------------------------------------------------------------ edits
    def one_undo(self, name: str, edit: Callable[[], Any]) -> Any:
        """Run *edit* as the one step that holds it, if it changed anything
        (Blender records an empty step too)."""
        with CoreUtils.undo_chunk(name, may_cancel=True) as chunk:
            chunk.begin()  # what it changed is known only once it has run
            answer = edit()
            if not answer:
                chunk.cancel()
        return answer

    def pull(
        self,
        reference: _LinkedReference,
        targets: List[str],
        path: str,
        fuzzy_matching: bool,
        dry_run: bool,
        pull_children: bool,
        pull_mode: str,
    ) -> Tuple[List[str], Dict[str, str]]:
        """Append each target fresh from the reference's ``.blend``
        (``ObjectSwapper``: a local copy with its data, materials and action)
        and graft it at its reference hierarchy position. A target is taken by
        its exact path, so *fuzzy_matching* is kept for the mirror; a colliding
        name takes a ``.001`` suffix."""
        # The library's full path map, whatever the diff filtered out.
        path_map = {
            HierarchySync.build_path(o): o for o in self.reference_nodes(reference)
        }
        swapper = ObjectSwapper(
            fuzzy_matching=fuzzy_matching,
            dry_run=dry_run,
            pull_mode=pull_mode,
            pull_children=pull_children,
        )

        def edit() -> bool:
            # From the CONVERTED .blend: libraries.load cannot open an .fbx.
            return swapper.pull_objects_from_reference(
                targets, reference.temp_blend or path, path_map
            )

        if dry_run:
            edit()
        else:
            self.one_undo("Hierarchy Sync: Pull Objects", edit)
        return swapper.pulled, swapper.left


class HierarchySyncSession(ptk.HierarchySyncSessionBase):
    """The reference held for a diff, the last analysis, and the scene calls
    the Hierarchy Sync panel makes (mirror of mayatk's ``HierarchySyncSession``).

    :class:`pythontk.HierarchySyncSessionBase` bound to
    :class:`BlenderHierarchySyncHost`; what it adds is the tree's own reads and
    edits of the Blender scene.
    """

    HOST = BlenderHierarchySyncHost()

    #: Globs the current scene's Open Scene dialog offers. The reference
    #: browser is a different contract: :meth:`reference_formats`.
    SCENE_FILE_TYPES = ("*.blend",)

    # ------------------------------------------------------------------ the scene
    @staticmethod
    def hierarchy_structure(nodes) -> Tuple[Dict[str, dict], List[str]]:
        """The tree a panel draws from *nodes* (mirror of mayatk's).

        Returns:
            ``({key: info}, root keys)``: each key is the object's hierarchy
            path (``HierarchySync.build_path``); ``info`` holds ``object`` (the
            object, what a tree item carries), ``short_name`` and
            ``display_name`` (its name -- no namespace to drop), ``node_name``
            (what ``NodeIcons`` resolves it by), ``type`` and ``parent`` (the
            parent's key, or ``None``).
        """
        items: Dict[str, dict] = {}
        roots: List[str] = []
        for obj in nodes:
            try:
                key = HierarchySync.build_path(obj)
                parent = obj.parent
                items[key] = {
                    "object": obj,
                    "short_name": obj.name,
                    "display_name": obj.name,
                    "node_name": obj.name,
                    "type": obj.type,
                    "parent": HierarchySync.build_path(parent)
                    if parent is not None
                    else None,
                }
                if parent is None:
                    roots.append(key)
            except Exception:
                continue
        return items, roots

    @staticmethod
    def clean_path(path: str) -> str:
        """*path* as the diff compares it: unchanged (Blender has no namespaces;
        a linked object keeps its source name)."""
        return path

    @staticmethod
    def node_path(node) -> str:
        """The name a pull takes *node* by: its hierarchy path (``""`` for a
        removed object or anything that is not one)."""
        if node is None or isinstance(node, str):
            return ""
        try:
            return HierarchySync.build_path(node)
        except (ReferenceError, AttributeError):
            return ""

    @staticmethod
    def node_name(node) -> str:
        """*node*'s name (``""`` for a removed object)."""
        if node is None or isinstance(node, str):
            return ""
        try:
            return node.name
        except (ReferenceError, AttributeError):
            return ""

    @staticmethod
    def node_alive(node) -> bool:
        """Whether *node* (a tree item's node) is an object still in the file."""
        if node is None or isinstance(node, str):
            return False
        try:
            node.name
        except (ReferenceError, AttributeError):
            return False
        return True

    def rename_nodes(self, pairs: Sequence[Tuple[Any, str]]) -> List[Optional[Any]]:
        """Rename each ``(object, new_name)`` pair, as one undo step.

        A removed object, an empty name or the name it already has is skipped;
        a collision takes Blender's ``.001`` suffix; a failure is logged.

        Returns:
            Per pair, in order: the renamed object, or ``None`` when it was not
            renamed.
        """
        results: List[Optional[Any]] = [None] * len(pairs)
        with CoreUtils.undo_chunk("Hierarchy Sync: Rename", may_cancel=True) as chunk:
            for i, (obj, new_name) in enumerate(pairs):
                if not new_name or not self.node_alive(obj):
                    continue
                old_name = obj.name
                if new_name == old_name:
                    continue
                chunk.begin()
                try:
                    obj.name = new_name
                except Exception as e:
                    self.logger.error(f"Failed to rename '{old_name}': {e}")
                    continue
                self.logger.info(f"Renamed '{old_name}' → '{obj.name}'")
                results[i] = obj
            if not any(r is not None for r in results):
                chunk.cancel()  # nothing changed: no empty step in the history
        return results

    def reparent_nodes(self, moves: Sequence[Tuple[Any, Any]]) -> int:
        """Reparent each ``(object, parent)`` move (``parent=None``: to the
        world), keeping world transforms, as one undo step.

        A move already in place is skipped; an object whose keyed transforms
        would evaluate differently under the new parent is warned about (a drag
        is deliberate), not refused.

        Returns:
            How many moves were attempted (a failed one is logged).
        """
        from blendertk.node_utils._node_utils import NodeUtils

        pending = []
        for obj, parent in moves:
            if not self.node_alive(obj):
                continue
            if parent is not None and not self.node_alive(parent):
                self.logger.warning(
                    "Drop target has no scene object — reparent skipped."
                )
                continue
            current = obj.parent
            # bpy hands out a fresh wrapper per access: compare by ==, never is.
            in_place = current is None if parent is None else current == parent
            if in_place:
                continue
            pending.append((obj, parent))
        if not pending:
            return 0

        with CoreUtils.undo_chunk("Hierarchy Sync: Drag Reparent"):
            for obj, parent in pending:
                try:
                    if HierarchySync._reparent_would_shift_animation(obj):
                        self.logger.warning(
                            f"'{obj.name}' has animation — its motion may change "
                            "under the new parent."
                        )
                    NodeUtils.set_parent([obj], parent, keep_transform=True)
                    if parent is None:
                        self.logger.info(f"Reparented '{obj.name}' to world")
                    else:
                        self.logger.info(
                            f"Reparented '{obj.name}' under '{parent.name}'"
                        )
                except Exception as e:
                    self.logger.error(f"Reparent failed for '{obj.name}': {e}")
        return len(pending)

    def delete_nodes(self, nodes: Sequence[Any]) -> List[str]:
        """Delete *nodes* and their descendants (``cmds.delete``'s reach), as
        one undo step.

        Returns:
            The deleted objects' names, descendants included. Raises what the
            delete raises.
        """
        live = [o for o in nodes if self.node_alive(o)]
        if not live:
            return []
        # The step never gates the caller's refresh: undo_push supplies the
        # window a Qt slot lacks, and never raises.
        with CoreUtils.undo_chunk("Hierarchy Sync: Delete Selected Objects"):
            return HierarchySync.delete_objects(live)

    @staticmethod
    def select_nodes(nodes: Sequence[Any]) -> int:
        """Select *nodes* (the first active), replacing the selection.

        Returns:
            How many were selected.
        """
        objects = [o for o in nodes if HierarchySyncSession.node_alive(o)]
        return len(CoreUtils.select(objects))

    @staticmethod
    def scene_path() -> str:
        """The open ``.blend``'s file, or ``""`` (unsaved, or no Blender)."""
        try:
            import bpy
        except ImportError:
            return ""
        return bpy.data.filepath or ""

    @staticmethod
    def workspace() -> str:
        """The current project's root, or ``""``."""
        try:
            from blendertk.env_utils._env_utils import EnvUtils

            return EnvUtils.get_env_info("workspace") or ""
        except Exception:
            return ""

    @staticmethod
    def recent_scenes() -> List[str]:
        """The recently opened ``.blend`` files, most recent first."""
        try:
            from blendertk.env_utils._env_utils import EnvUtils

            return EnvUtils.get_recent_files() or []
        except Exception:
            return []

    @staticmethod
    def open_scene(path: str) -> None:
        """Open *path* as the current file (Maya's forced ``file -open``).
        Raises ``RuntimeError`` on failure."""
        import bpy

        bpy.ops.wm.open_mainfile(filepath=path)

    @staticmethod
    def reference_formats() -> List[str]:
        """The extensions a reference may have (what the staging accepts)."""
        return HierarchySync.get_supported_formats()
