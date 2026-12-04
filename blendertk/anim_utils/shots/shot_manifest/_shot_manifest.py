# !/usr/bin/python
# coding=utf-8
"""Blender Shot Manifest adapter — the DCC layer over pythontk's manifest engine.

Mirror of mayatk's ``anim_utils.shots.shot_manifest._shot_manifest`` at the
class level (:class:`BlenderShotManifest` ↔ ``ShotManifest``).  The CSV parsing,
column mapping, behavior keying-math, range resolution, and build planning all
live once, pure, in ``pythontk.core_utils.engines.shots.manifest``; this class
subclasses that engine's :class:`~pythontk.ShotManifest` and overrides only its
scene hooks:

- ``_resolve_fps`` → ``scene.render.fps / fps_base`` (cached per cycle);
- ``_measure_audio`` → the source file probed headlessly (``aud``), falling
  back to an already-placed VSE strip's path;
- ``_audio_grow_duration`` → the Blender-bound ``Behaviors.compute_duration``;
- name resolution → the store's ``resolve_member``, which the engine's
  ``_resolve_object`` asks (no override here);
- ``_discover_scene_objects`` / ``_filter_to_animated`` → objects whose
  transform channels actually *vary* in a shot's range (fcurve walk, cached
  per cycle — flat keys are boundary markers, same rule as Maya);
- assess seams (``_object_exists`` / ``_keyframe_range`` / ``_audio_exists`` /
  ``_verify_behavior``) → ``bpy.data`` / fcurve / VSE queries;
- ``apply_behaviors`` / ``_apply_one`` → :meth:`Behaviors.apply_to_shots` /
  :meth:`Behaviors.apply_behavior` with the Blender appliers (:mod:`.behaviors`):
  fades dual-keyed on :class:`RenderOpacity`'s ``opacity`` + stepped
  ``hide_render``, audio placed as VSE sound strips;
- ``_key_samples`` / ``_delete_keys`` → a behavior's fcurve keys, named by
  :meth:`BlenderShotsHost.curve_key` -- what a build claims as its own and
  releases;
- the placing hooks (``_placement_scene`` / ``_placement_target`` measure the
  scene, ``_make_helper`` / ``_pose_helper`` make or move what
  ``ptk.ManifestPlacement.plan`` says, ``_helper_pose`` reads one back) → the
  camera (a picture's) or empty (a viewpoint's, an arrow's) a placing row
  happens at, made where the scene has none, as mayatk's;
- ``rewire_audio`` → no-op (a VSE strip is its own playback node; Maya needs
  the compositor to materialize DG audio nodes from keyed tracks);
- ``_sequencer`` → Blender's ``ShotSequencer``, which ``insert_planned``
  inserts through: the shots an insert moves take their keys and VSE strips
  with them.

One divergence, kept on purpose: an audio behavior claims nothing and
``_placed_clip_keys`` keeps the engine's ``[]``.  A clip here is one VSE strip,
not keys -- a build re-places it (``apply_audio_clip`` moves the strip) but
never takes one out, so a clip the doc drops keeps its strip and Assess lists
it under no ``dropped_behaviors``.  Maya claims a clip's track keys, so a build
there removes a dropped clip.  Claiming the strip would need a stand-in key
whose release deletes the strip -- and the strip is where the clip's source
path lives, which a re-apply that cannot re-create it would lose.
"""

import contextlib
import functools
import logging
from typing import Dict, List, Optional, Tuple

import pythontk as ptk
from pythontk import ShotManifest, BuilderObject

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.shots._shots import BlenderShotsHost, ShotStore

log = logging.getLogger(__name__)


class _ShotManifestInternal(object):
    """Internal helpers for BlenderShotManifest."""

    @staticmethod
    def _measure_audio_obj(obj: BuilderObject, fps: float) -> Optional[float]:
        """Length in frames of *obj*'s audio source (path, or a placed strip's path)."""
        from blendertk.anim_utils.shots.shot_manifest.behaviors._behaviors import (
            Behaviors,
        )

        src = getattr(obj, "source_path", "") or ""
        if not src:
            src = Behaviors._track_source_path(getattr(obj, "name", "") or "")
        if not src:
            return None
        try:
            frames, _ = Behaviors._audio_duration_frames(src, fps)
        except Exception as exc:
            log.debug("audio duration probe failed for %r: %s", obj.name, exc)
            return None
        return float(frames) if frames > 0 else None

    @staticmethod
    def _scene_fps() -> float:
        """Scene FPS (``fps / fps_base``), or 24 when Blender is unavailable."""
        try:
            import bpy

            scene = bpy.context.scene
            base = scene.render.fps_base or 1.0
            return float(scene.render.fps) / float(base)
        except Exception:
            return 24.0

    @staticmethod
    def _transform_fcurves(obj) -> list:
        """*obj*'s fcurves on standard transform channels."""
        return [
            fc
            for fc in AnimUtils.get_fcurves(obj)
            if BlenderShotsHost.is_transform_path(fc.data_path)
        ]


class BlenderShotManifest(ShotManifest, _ShotManifestInternal):
    """:class:`pythontk.ShotManifest` with the scene hooks bound to Blender.

    Only the DCC-reaching hooks are overridden; the planner
    (``update`` / ``_compute_plan`` / ``_execute_plan``), the ``sync``
    orchestrator, and ``assess`` are inherited unchanged from the pure engine.
    """

    # ---- fps / audio measurement ----------------------------------------

    def _resolve_fps(self) -> float:
        """Return scene FPS, or 24 when Blender is unavailable.

        Cached per instance; cleared at the top of ``update`` so a single
        build queries the scene once instead of twice per shot.
        """
        if self._fps_cache is not None:
            return self._fps_cache
        self._fps_cache = _ShotManifestInternal._scene_fps()
        return self._fps_cache

    def _measure_audio(self, obj: BuilderObject) -> Optional[float]:
        """Audio-clip length in frames via source path or placed strip."""
        return _ShotManifestInternal._measure_audio_obj(obj, self._resolve_fps())

    def _sequencer(self):
        """Blender's ``ShotSequencer``: an insert moves the later shots' keys
        and strips with them.  Imported on use, like the store edits that
        need it."""
        from blendertk.anim_utils.shots.shot_sequencer._shot_sequencer import (
            ShotSequencer,
        )

        return ShotSequencer(store=self.store)

    def _audio_grow_duration(self, audio_objs: List[BuilderObject]) -> float:
        """Content-driven duration for an existing audio step.

        Routes through the Blender-bound ``behaviors.compute_duration`` (which
        resolves placed-strip paths and probes files itself) — imported lazily
        from the package, the established mock seam.
        """
        from blendertk.anim_utils.shots.shot_manifest.behaviors import Behaviors

        return Behaviors.compute_duration(audio_objs, fallback=0.0)

    # ---- behavior application / audio rewire ------------------------------

    def apply_behaviors(self) -> Dict[str, list]:
        """Apply detected behaviors to Blender objects (fades, highlights,
        audio strips), each keyed from the scene's effect recipe.

        Lazy package import preserves the ``...behaviors.Behaviors`` mock seam.
        Guards (locked / zero-duration shots, existing keys, already-placed
        strips) live in the engine's build loop (``Behaviors.apply_to_shots``),
        shared with mayatk.
        """
        from blendertk.anim_utils.shots.shot_manifest.behaviors import Behaviors

        # Shots a build keeps (locked, or edited by hand) get no behavior
        # pass, and behavior types turned off or marked are neither keyed nor
        # released (``sync`` marks the marked ones).
        return Behaviors.apply_to_shots(
            self._behavior_shots(),
            apply_fn=functools.partial(
                Behaviors.apply_behavior, recipe=self.recipe, fps=self._resolve_fps()
            ),
            store=self.store,
            resolve_fn=lambda name: self._resolve_object(name)[0],
            conflict_fn=lambda node, b, s, e: bool(self.unowned_keys(node, b, s, e)),
            release_fn=lambda shot, name, b: self.release_authored(
                shot.shot_id, name, b
            ),
            skip_behaviors=self.unkeyed_behaviors,
        )

    @staticmethod
    def rewire_audio(tracks: Optional[List[str]] = None) -> Dict[str, List[str]]:
        """Reconcile audio playback nodes with keyed track state — no-op in Blender.

        Maya materializes DG audio nodes from keyed ``audio_clips`` tracks via
        the compositor; a VSE sound strip is already both the track and its
        playback node, so there is nothing to reconcile.  Kept for name parity
        so callers stay branch-free.

        Parameters:
            tracks: Accepted for signature parity; unused.

        Returns:
            ``{"created": [], "updated": [], "deleted": []}``.
        """
        return {"created": [], "updated": [], "deleted": []}

    # ---- assess seams ----------------------------------------------------

    def _object_exists(self, name: str) -> bool:
        try:
            import bpy
        except ImportError:
            return True
        return name in bpy.data.objects

    def _verify_behavior(
        self,
        obj: str,
        behavior: str,
        start: float,
        end: float,
        anchor_override: Optional[float] = None,
    ) -> bool:
        # Lazy package import — the established ``...behaviors.Behaviors``
        # mock seam.  Routes on the template's ``verify.mode`` (exact /
        # values_in_range / audio_clip) exactly like mayatk.
        from blendertk.anim_utils.shots.shot_manifest.behaviors import Behaviors

        return Behaviors.verify_behavior(
            obj,
            behavior,
            start,
            end,
            anchor_override=anchor_override,
            recipe=self.recipe,
            fps=self._resolve_fps(),
        )

    def _keyframe_range(self, obj_name: str) -> Optional[Tuple[float, float]]:
        return self._default_keyframe_range(obj_name)

    def _audio_exists(self, name: str) -> bool:
        return self._default_audio_exists(name)

    # ---- behavior-key ownership seams --------------------------------------

    def _key_samples(
        self, obj: str, behavior: str, start: float, end: float
    ) -> List[Tuple[str, float]]:
        """Keys in ``[start, end]`` on the fcurves *behavior* keys on *obj*
        (``Behaviors._behavior_paths``), by :meth:`BlenderShotsHost.curve_key`."""
        try:
            import bpy
        except ImportError:
            return []
        from blendertk.anim_utils.shots.shot_manifest.behaviors import Behaviors

        node = bpy.data.objects.get(obj)
        if node is None:
            return []
        paths = set(Behaviors._behavior_paths(node, behavior))
        out: List[Tuple[str, float]] = []
        for fc in AnimUtils.get_fcurves(node):
            if fc.data_path not in paths:
                continue
            key = BlenderShotsHost.curve_key(node.name, fc.data_path, fc.array_index)
            for kp in fc.keyframe_points:
                if start - 1e-6 <= kp.co[0] <= end + 1e-6:
                    out.append((key, kp.co[0]))
        return out

    def _delete_keys(self, curve: str, times: List[float]) -> None:
        try:
            import bpy  # noqa: F401
        except ImportError:
            return
        # The curve by its identity (``BlenderShotsHost.curve_key``).
        fc = BlenderShotsHost.fcurve_for_key(curve)
        if fc is None:
            return
        doomed = [
            kp
            for kp in fc.keyframe_points
            if any(abs(kp.co[0] - t) <= 1e-3 for t in times)
        ]
        for kp in reversed(doomed):
            fc.keyframe_points.remove(kp)

    def _is_asset_candidate(self, name: str) -> bool:
        """An object a doc would list: not a camera, light, armature or speaker."""
        try:
            import bpy
        except ImportError:
            return True
        node = bpy.data.objects.get(name)
        return node is not None and node.type not in (
            "CAMERA",
            "LIGHT",
            "LIGHT_PROBE",
            "ARMATURE",
            "SPEAKER",
        )

    def _apply_one(self, node: str, behavior: str, start: float, end: float, **kwargs):
        from blendertk.anim_utils.shots.shot_manifest.behaviors import Behaviors

        return Behaviors.apply_behavior(node, behavior, start, end, **kwargs)

    def _ensure_state(self, target: str, state: str) -> Tuple[str, str]:
        """Make sure the emissive groups *target* wears have the state *state*:
        ``EmissiveGroups.ensure_state`` of the groups whose faces lie on
        *target* or under it (``EmissiveGroups.groups_on``) -- mirror of
        mayatk's.

        Returns:
            ``EmissiveGroups.ensure_state``'s ``(outcome, why)``, or
            ``("skipped", why)`` where *target* is not one object of the scene.
        """
        try:
            import bpy
        except ImportError:
            return super()._ensure_state(target, state)
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        node, reason = self._resolve_object(target)
        part = bpy.data.objects.get(node) if reason == "found" else None
        if part is None:
            return "skipped", "it is not one object of the scene"
        under = [part.name] + [o.name for o in part.children_recursive]
        return EmissiveGroups.ensure_state(EmissiveGroups.groups_on(under), state)

    @contextlib.contextmanager
    def _placing(self):
        """The frame as it was, once the helpers are placed (they are made through
        ``bpy.data``: the selection is never touched)."""
        try:
            import bpy  # noqa: F401 -- outside Blender there is no frame to keep
        except ImportError:
            yield
            return
        from blendertk.core_utils._core_utils import CoreUtils

        with CoreUtils.preserved_frame():
            yield

    @staticmethod
    def _shown_bounds(obj) -> Optional[Tuple[Tuple[float, ...], Tuple[float, ...]]]:
        """The world box ``(low, high)`` of what *obj* and what is under it show,
        or ``None`` where nothing there has a shape."""
        from blendertk.xform_utils._xform_utils import XformUtils

        shaped = [o for o in [obj] + list(obj.children_recursive) if o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META")]
        box = XformUtils.get_bounding_box(shaped) if shaped else None
        return None if box is None else (tuple(box["min"]), tuple(box["max"]))

    def _placement_scene(self, frame: Optional[float]) -> Optional["ptk.PlacementScene"]:
        """The scene at *frame*, ``Z`` up, in its own unit: its floor (the lowest point
        of everything it shows: a part's own group may start above it) and rays
        through every mesh the window's view layer shows then (``ptk.SpotPlacement``:
        a picture stands where its part is seen, never behind what hides it) --
        mirror of mayatk's."""
        try:
            import bpy
        except ImportError:
            return None
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.core_utils.units import Units
        from blendertk.core_utils.mesh_rays import MeshRays
        from blendertk.xform_utils._xform_utils import XformUtils

        scene = bpy.context.scene
        if frame is not None:
            scene.frame_set(int(round(frame)))
        shown = [o for o in scene.objects if o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META")]
        # The layer on screen: the window's (windowless, a bare visible_get reads the scene's default layer).
        layer = CoreUtils._active_view_layer()
        meshes = [o.name for o in scene.objects if o.type == "MESH" and o.visible_get(view_layer=layer)]
        return ptk.PlacementScene(
            up=2,
            unit=1.0 / Units.metres_per("working"),
            floor=XformUtils.get_bounding_box(shown, "zmin") if shown else None,
            rays=MeshRays().rays(meshes) if meshes else None,
        )

    def _placement_target(self, target: str, scene: "ptk.PlacementScene") -> Optional["ptk.PlacementTarget"]:
        """*target* and its delivery (its topmost parent) by their world bounds -- a
        target with no shape under it (an empty) a point where it stands -- with
        the meshes under it as the rays' owners that are it; ``None`` where it is
        no object of the scene."""
        import bpy

        node, reason = self._resolve_object(target)
        part = bpy.data.objects.get(node) if reason == "found" else None
        if part is None:
            return None
        delivery = part
        while delivery.parent is not None:
            delivery = delivery.parent
        here = tuple(part.matrix_world.translation)
        box = self._shown_bounds(part) or (here, here)
        whole = self._shown_bounds(delivery) or box
        mine = {part.name} | {o.name for o in part.children_recursive}
        owners = [m for m in getattr(scene.rays, "owners", None) or () if m in mine]
        return ptk.PlacementTarget(part.name, delivery.name, box, whole, owners)

    def _target_problem(self, target: str) -> str:
        """Why no helper is placed by *target*: it is not one object of the scene --
        mirror of mayatk's."""
        _node, reason = self._resolve_object(target)
        if reason == "ambiguous":
            return "several objects of the scene answer to '%s': name it by the end of its path that tells it apart" % target
        return "" if reason == "found" else "'%s' is not in the scene" % target

    @staticmethod
    def _world(plan: "ptk.HelperPlan"):
        """*plan*'s world matrix as Blender holds one: an axis a column."""
        from mathutils import Matrix

        (x, y, z), p = plan.axes, plan.position
        return Matrix(((x[0], y[0], z[0], p[0]), (x[1], y[1], z[1], p[1]), (x[2], y[2], z[2], p[2]), (0.0, 0.0, 0.0, 1.0)))

    def _make_helper(self, name: str, plan: "ptk.HelperPlan") -> Optional[str]:
        """A camera (a picture's) or an empty (a viewpoint's, an arrow's) named
        *name*, as *plan* says, in the collection of what it rides: its world
        matrix, a child of what it rides with that pose kept.  A camera's lens
        gives ``ManifestPlacement.VIEW_ANGLE`` over its sensor's height.  A helper
        it could not finish is removed -- mirror of mayatk's (name + behavior).

        Returns:
            The helper's name, or ``None`` where what it rides is no object.
        """
        try:
            import bpy
        except ImportError:
            return None
        from blendertk.rig_utils._rig_utils import RigUtils

        parent = bpy.data.objects.get(plan.rides)
        if parent is None:
            return None
        home = parent.users_collection[0] if parent.users_collection else bpy.context.scene.collection
        made = lens = None
        try:
            if plan.kind == "camera":
                lens = bpy.data.cameras.new(name)
                lens.sensor_fit = "VERTICAL"
                lens.lens = ptk.ManifestPlacement.focal_length(lens.sensor_height)
                made = bpy.data.objects.new(name, lens)
                home.objects.link(made)
            else:
                made = RigUtils.create_locator(name, display_type="ARROWS", size=plan.size, collection=home)
            # Parented as the scene stands at its step: it rides its part from there.
            made.parent = parent
            made.matrix_parent_inverse = parent.matrix_world.inverted()
            made.matrix_world = self._world(plan)
        except Exception:
            if made is not None:
                bpy.data.objects.remove(made, do_unlink=True)
            if lens is not None:
                bpy.data.cameras.remove(lens)
            raise
        return made.name

    def _pose_helper(self, name: str, plan: "ptk.HelperPlan") -> bool:
        """Helper *name* put where *plan* says, under the parent it has now."""
        try:
            import bpy
        except ImportError:
            return False
        obj = bpy.data.objects.get(name)
        if obj is None:
            return False
        obj.matrix_world = self._world(plan)
        return True

    def _helper_pose(self, name: str) -> Optional[List[float]]:
        """Helper *name*'s matrix under its parent (``matrix_local``), an axis a row
        and its position last, as mayatk's reads one."""
        try:
            import bpy
        except ImportError:
            return None
        obj = bpy.data.objects.get(name)
        if obj is None:
            return None
        m = obj.matrix_local
        return [float(m[row][col]) for col in range(4) for row in range(4)]

    # ---- scene walks (fcurve acquisition) ---------------------------------

    def _discover_scene_objects(
        self, start: float, end: float, exclude_names=None
    ) -> List[str]:
        """Find objects with non-flat transform animation in ``[start, end]``.

        Only objects with keys on standard transform channels whose values
        actually change (variance > 1e-4) are returned.  Objects with flat
        keys or animated exclusively on custom properties are treated as
        boundary markers and excluded — the same rule as Maya.

        What *exclude_names* -- the step's doc names and its shot's members
        as stored -- names is left out, as mayatk's (``ShotStore.name_pairs``
        through the store's host): a bare name the objects of it, a path's
        tail the objects whose parents it ends (an object's name holds no
        path: ``BlenderShotsHost.member_lineage``).

        The object → transform-fcurve map is built once per assess/update
        cycle and cached on ``self._animated_transforms``.
        """
        try:
            import bpy  # noqa: F401 — availability probe
        except ImportError:
            return []
        animated = self._transform_curve_map()
        known = {member for _name, member in ShotStore.name_pairs(exclude_names or (), animated, self.store.host)}
        return [
            name
            for name in sorted(animated)
            if name not in known
            and any(
                self._curve_varies_in_range(crv, start, end) for crv in animated[name]
            )
        ]

    def _transform_curve_map(self) -> Dict[str, list]:
        """Object name → transform-channel fcurves map, cached per cycle.

        Walks every object in the scene, so it is computed at most once per
        assess/update cycle (both entry points clear
        ``self._animated_transforms``) and shared by every per-step check.
        """
        if self._animated_transforms is None:
            import bpy

            scene = bpy.context.scene
            objects = scene.objects if scene is not None else ()
            amap = {}
            for o in objects:
                crvs = self._transform_fcurves(o)
                if crvs:
                    amap[o.name] = crvs
            self._animated_transforms = amap
        return self._animated_transforms

    def _curve_varies_in_range(self, crv, start: float, end: float) -> bool:
        """True if fcurve *crv*'s value varies by >1e-4 within ``[start, end]``.

        Each curve's ``(times, values)`` are read once per cycle and range
        checks are evaluated in Python — S steps × C curves used to mean S×C
        keyframe walks; now it's C.
        """
        if self._curve_data is None:
            self._curve_data = {}
        # Keyed on the FCurve itself, NOT (action, data_path, array_index): for
        # an action fcurve ``crv.id_data`` is the ACTION, and AnimUtils.get_fcurves
        # is slot-aware, so two objects sharing one action through different
        # slots produce distinct curves that collide on that tuple -- the second
        # would then read the first's samples and be mis-classified.
        key = crv.as_pointer()
        data = self._curve_data.get(key)
        if data is None:
            times = [float(kp.co[0]) for kp in crv.keyframe_points]
            values = [float(kp.co[1]) for kp in crv.keyframe_points]
            data = self._curve_data[key] = (times, values)
        times, values = data
        window = [v for t, v in zip(times, values) if start <= t <= end]
        return bool(window) and (max(window) - min(window)) > 1e-4

    def _filter_to_animated(
        self, objects: List[str], start: float, end: float
    ) -> List[str]:
        """Return only objects that have non-flat transform animation in range.

        Looks each KNOWN name up directly (O(len(objects)), not O(scene));
        flat or custom-property-only animation is excluded, as in discovery.
        """
        if not objects:
            return []
        try:
            import bpy
        except ImportError:
            return list(objects)
        result = []
        for name in objects:
            obj = bpy.data.objects.get(name)
            if obj is None:
                continue
            if any(
                self._curve_varies_in_range(crv, start, end)
                for crv in self._transform_fcurves(obj)
            ):
                result.append(name)
        return result

    # ---- default seam implementations (kept as named statics for tests) ----

    @staticmethod
    def _default_audio_exists(name: str) -> bool:
        """Return True if a VSE sound strip named *name* exists."""
        try:
            from blendertk.audio_utils._audio_utils import AudioUtils

            return bool(AudioUtils.get_clip(name))
        except Exception:
            return False

    @staticmethod
    def _default_keyframe_range(obj_name: str) -> Optional[Tuple[float, float]]:
        """Query the full keyframe time range for an object in Blender."""
        try:
            import bpy
        except ImportError:
            return None
        obj = bpy.data.objects.get(obj_name)
        if obj is None:
            return None
        times = [
            kp.co[0]
            for fc in AnimUtils.get_fcurves(obj)
            for kp in fc.keyframe_points
        ]
        return (min(times), max(times)) if times else None

    # ---- from_csv ----------------------------------------------------------

    @classmethod
    def from_csv(cls, filepath, store=None, columns=None, post_process=None):
        """Parse a CSV and return a ready-to-build engine.

        The default store is the active one (:meth:`ShotStore.active`, which
        installs Blender's scene persistence through the store's host).
        """
        return super().from_csv(
            filepath,
            store=store or ShotStore.active(),
            columns=columns,
            post_process=post_process,
        )
