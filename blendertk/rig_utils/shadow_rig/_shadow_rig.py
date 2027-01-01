# !/usr/bin/python
# coding=utf-8
"""Shadow Rig engine — tentacle's Shadow Rig panel (``slots/tools/shadow_rig.py``) drives it.

Blender port of mayatk's ``rig_utils.shadow_rig`` (``btk.ShadowRig`` ↔ ``mtk.ShadowRig``): a
projected-shadow rig for engine export — a quad plane on the ground carrying the targets'
shadow as a PNG, its transform driven to follow the source so it reads as a cast shadow.

**The shadow is the real projection.** The targets' geometry is projected onto the ground
plane through the source and rasterized where it lands (``pythontk.ImgUtils.rasterize_shadow``
over ``pythontk.ShadowProjection``): an overhead source draws the footprint, a low sun the long
stretched shape, a near lamp the perspective-grown head, and a source with a size (an area
light, a sun's angular disc) a penumbra widening away from the contact. A ``SUN`` light is
projected along its direction (world -Z) instead of from a position; any other object casts
from where it sits.

**Live placement.** Between rasterizations the plane follows the projection's *model* — the
shadow of the targets' bounding cylinder, a handful of clamps and ratios — so its heading, reach,
perspective growth and slide (a target leaving the ground) track the source and the target. The
canvas the PNG was drawn into is stamped on the plane as fractions of that model
(``canvasU0..canvasW1``), which is what re-places it at any source position; **Recalculate
Silhouette** re-renders the PNG when the silhouette itself has gone stale. ``groundHeight`` is a
prop the drivers read, so a raised floor is a post-create edit.

**Coordinate system.** Maya is Y-up (ground = XZ, plane rotates about Y); Blender is **Z-up**
(ground = XY, plane rotates about **Z**). The shared model takes the up axis as a parameter
(``up=2`` here) and defines the across-bearing axis identically in both (``w = (u[1], -u[0])``,
the plane's local +X), so one rasterized texture reads the same way in either DCC. The plane's
local +Y heads away from the source; ``R_z(t)`` sends +Y to ``(-sin t, cos t)``, so the Z
rotation is ``atan2(-ux, uy)``.

**Drivers, not an expression.** Maya wires the model into one ``expression`` node; Blender caps a
driver expression at 255 characters and evaluates each channel separately, so the model is split
into driven intermediates: level 1 on the rig group (reads the source and contact transforms and
the plane's stamps), level 2 on the contact empty (reads level 1), and the plane's channels read
both — each level on its own ID, so no driver reads a driven property of its own datablock (a
depsgraph cycle). Expressions are **branchless arithmetic** (``min``/``max``/``sqrt``/``atan2``/
``pow``) so they stay on Blender's fast driver parser — a Python ternary would force the slow
full-Python parser (and a security gate). A sun's direction is read straight off its
``matrix_world`` column (a ``SINGLE_PROP`` path), written as a point a very long way back along
the ray so the one model body serves both source kinds. The fade (pythontk
``ShadowProjection.fade``, from the stamps the record publishes: ``shadowIntensity``,
``falloffPower``, ``fadeHeight``) lives on the material's ``opacity`` Value node (a different
ID) and the plane's ``opacity`` prop mirrors it: the viewport's preview of the fade every reader
evaluates from the record. Nothing keys it -- a bake holds it at the plane's intensity and
turns the material's driver into a follower of the prop.

Material: unlit **black Emission** mixed against a **Transparent BSDF** by ``tex.alpha ×
opacity`` — a node graph, so it renders the silhouette and the fade per pixel. The PNG is
persisted via ``bpy.data.images`` (no cv2/PIL dependency); the rasterizer's rows run from the
light-side edge, which Blender's bottom-up pixel rows put on the plane's ``V = 0`` (near) edge.
The materials record states the material unlit (``MaterialRecords._unlit_materials``), which
the GLB writes ``KHR_materials_unlit``: FBX2glTF makes it lit PBR, and the environment's
specular made a shadow brighter than its floor.

**Re-attaching.** The plane links its targets, source and contact (ID pointers; the targets by
name too, a JSON list), and stamps its measurements and canvas, so :meth:`ShadowRig.for_node` /
:meth:`ShadowRig.from_plane` rebuild an instance from any of the rig's objects for the panel's
Utility section: :meth:`set_source`, :meth:`rebuild`, :meth:`unbake_planes`,
:meth:`refresh_silhouette`, :meth:`delete_rigs` — on rigs built in an earlier session too.
A shadow that no longer moves (its links broken on purpose) becomes a plain textured plane
with :meth:`ShadowRig.detach_planes` -- one unlit material and one PNG, nothing of the rig
left to export.

**Engine hand-off.** ``refresh_export_metadata`` publishes a ``shadows`` JSON channel
onto the shared ``data_export`` carrier (``btk.DataNodes``) at authoring time
(create/bake/delete), and is registered in ``FbxUtils.PRODUCERS`` so the Scene Exporter
re-refreshes it at export time. A Unity importer of the record joins records to the
imported planes by GameObject name and finishes the Unity setup automatically. Every plane
carries its horizon map (baked at export where it has none) and its fade's terms; no plane's
fade is keyed, so the planes take no part in the ``render_effects`` record.

``import bpy`` / ``numpy`` are deferred into the call bodies and the Qt-only ``uitk`` helper into
its method, so the module resolves headless and loads under the workspace ``.venv``.
"""

import contextlib
import json
import math
import os

import pythontk as ptk
from pythontk.core_utils.engines.lighting.shadow_images import ShadowImages
from pythontk.core_utils.engines.lighting.shadow_rig import (
    PureShadowRigHost,
    ShadowRigBase,
)

from blendertk.rig_utils._rig_utils import RigUtils


class BlenderShadowRigHost(PureShadowRigHost):
    """The open file, as the shared rules of the Shadow Rig reach it
    (``ShadowRigHost``). Blender holds each image as a datablock, which is what
    a material samples, so a map is written and shown through its own."""

    def planes(self, nodes=None):
        return ShadowRig.find_shadow_planes(nodes)

    def rig(self, plane):
        rig = ShadowRig.from_plane(plane)
        if rig is None:
            raise ValueError(ShadowRig._unlinked_reason(plane))
        return rig

    def create(self, targets, **options):
        return ShadowRig.create(targets, **options)

    def delete(self, plane):
        ShadowRig.delete_rigs([plane])

    def set_aside(self, plane):
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        if ShadowPreview.is_attached(plane):
            ShadowPreview.detach(plane)
        group, contact = ShadowRig._own_support(plane)
        if group is not None and not ptk.ShadowRecord.is_rig_group(group.name):
            group = None
        drawn = [b for b in (plane.data, *ShadowRig._worn(plane)) if not ShadowRig._shared(plane, b)]
        names = {block: block.name for block in (plane, group, contact, *drawn) if block}

        def call(prefix):
            for block, name in names.items():
                block.name = f"{prefix}{name}"

        call("aside_")
        return plane, lambda: call("")

    def rename(self, plane, name):
        plane.name = name
        return plane

    def name(self, plane):
        return plane.name

    def key(self, plane):
        return getattr(plane, "session_uid", None) or getattr(plane, "name", str(plane))

    def locked(self, plane):
        return ("linked", "library file") if ShadowRig._linked(plane) else None

    def fixed(self, plane):
        """A linked plane with no library override: what is set on it is gone when
        the file is opened again."""
        return bool(plane.library)

    def borrows(self, plane):
        """A copy wears the material of the plane it was made from and, linked,
        shares its mesh; a library override keeps the library's material. The
        override keeps the library's mesh for good."""
        mesh = [] if plane.override_library else [plane.data]
        drawn = (*mesh, *ShadowRig._worn(plane), ShadowRig._plane_texture_image(plane))
        return any(ShadowRig._shared(plane, block) for block in drawn if block is not None)

    def give_own(self, plane):
        ShadowRig._give_own(plane)

    def other_images(self):
        """What the interface shows is no reader, nor is a material no object
        wears: a rig a preview rolled back leaves one."""
        import bpy

        planes = set(self.planes())
        others = (o for o in bpy.data.objects if o not in planes)
        alone = {m for plane in planes for m in ShadowRig._worn(plane)}
        alone -= {m for o in others for m in ShadowRig._worn(o)}
        users = bpy.data.user_map(subset=[img for img in bpy.data.images if img.filepath_raw])
        for img, readers in users.items():
            for reader in readers:
                shown = reader.id_type in ("SCREEN", "WINDOWMANAGER", "WORKSPACE")
                unworn = reader.id_type == "MATERIAL" and not reader.users
                if not (shown or unworn or reader in alone):
                    yield bpy.path.abspath(img.filepath_raw, library=img.library)
                    break

    def is_live(self, plane):
        return ShadowRig.plane_is_live(plane)

    def read(self, plane, name, default=None):
        try:
            value = plane.get(name)
        except ReferenceError:
            return default
        return default if value is None else value

    def stamp(self, plane, values):
        for name, value in values.items():
            plane[name] = value
            if plane.override_library:  # else the library's value is back on open
                plane.property_overridable_library_set(f'["{name}"]', True)

    def record(self, plane, ctx):
        # Meters per Blender unit in the written file: the stamps are Blender
        # units, the record meters.
        return ShadowRig.plane_record(plane, ctx.unit(ShadowRig.unit_scale))

    def store(self):
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes

    def texture_dir(self):
        return ShadowRig.default_texture_dir()

    def read_png(self, path):
        import numpy as np
        import bpy

        img = None
        try:
            img = bpy.data.images.load(str(path), check_existing=False)
            img.colorspace_settings.name = "Non-Color"  # data, not color
            w, h = int(img.size[0]), int(img.size[1])
            if not (w and h):
                return None
            buf = np.empty(w * h * int(img.channels), dtype=np.float32)
            img.pixels.foreach_get(buf)
            arr = buf.reshape(h, w, int(img.channels))[::-1]
            return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        except (RuntimeError, ValueError):
            return None
        finally:
            if img is not None:
                bpy.data.images.remove(img)

    def save_png(self, path, pixels, name, author=""):
        return ShadowRig._save_image(name, pixels, path, flip=True, author=author)

    def release_map(self, path):
        import bpy

        for img in ShadowRig._images_at(path):
            if img.users == 0:
                bpy.data.images.remove(img)

    def bound_map(self, plane):
        import bpy

        img = ShadowRig._plane_texture_image(plane)
        if img is None or not img.filepath_raw:
            return None
        # A linked plane's ``//`` is its library's folder, not this file's.
        path = bpy.path.abspath(img.filepath_raw, library=img.library)
        return os.path.normpath(path).replace("\\", "/")

    def show_map(self, plane, image):
        import bpy

        if isinstance(image, str):
            path, image = image, ShadowRig._loaded_image(image)
            if image is None:
                # The material names the file as a missing one, never the image
                # it showed before (an atlas, which a Recalculate would then
                # write over).
                stem = os.path.splitext(os.path.basename(path))[0]
                image = bpy.data.images.new(stem, 1, 1, alpha=True)
                image.source = "FILE"
                image.filepath_raw = ShadowRig._held_path(path)
        for node in ShadowRig._map_nodes(plane):
            node.image = image

    def shown_width(self, plane):
        img = ShadowRig._plane_texture_image(plane)
        return (int(img.size[0]) or None) if img is not None else None

    def remap_uvs(self, plane, remap):
        layers = getattr(plane.data, "uv_layers", None)
        uv = (layers.get("UVMap") or layers.active) if layers else None
        for loop in uv.data if uv is not None else ():
            loop.uv = remap(loop.uv)

    def publish(self, spec, record, taken_back=()):
        from blendertk.env_utils.fbx_utils import FbxUtils

        # What the commit stored; one it refused is said there, left as stored.
        committed = FbxUtils.publish_authored({spec: record}, taken_back={spec: taken_back})
        return committed.published(spec)

    def previewed(self, plane):
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        return ShadowPreview.is_attached(plane)

    def preview(self, plane):
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        ShadowPreview.attach(plane)


class ShadowRig(ShadowRigBase, ptk.LoggingMixin):
    """Projected-shadow rig for engine export (mirror of mayatk's ``ShadowRig``)."""

    HOST = BlenderShadowRigHost()

    MODES = ("orbit",)
    #: Where a new source stands when there is nothing to measure (:meth:`source_position`).
    DEFAULT_SOURCE_POSITION = (5.0, 5.0, 10.0)
    # The plane's fade channel — Maya's RenderOpacity attr of the same name.
    OPACITY_ATTR = "opacity"
    # Rename-proof handles the re-attach paths need once the instance is gone.
    _TARGETS_PROP = "shadowRigTargets"  # the targets' names (JSON), what a release before 0.34 reads
    _LINKS_PROP = ptk.ShadowRecord.TARGET_LINKS  # ID pointers to them, each under its place
    _SOURCE_PROP = "shadowRigSource"  # ID pointer to the source object
    _CONTACT_PROP = "shadowContact"  # ID pointer to the contact empty
    # The contact's name after its base, mayatk's (a saved name: the record states it).
    _CONTACT_SUFFIX = "_contact_loc"
    # What the silhouette was drawn from and of, which is what makes it stale:
    # the source's bearing and distance in the contact's own frame, and where
    # each target stood in that frame. The names of the stamps are the shared
    # model's (``ptk.ShadowRecord``).
    _BEARING_PROPS = ptk.ShadowRecord.BEARING
    _DISTANCE_PROP = ptk.ShadowRecord.DISTANCE
    _LAYOUT_PROP = ptk.ShadowRecord.LAYOUT
    # The canvas the PNG covers, as fractions of the projection model.
    _CANVAS_PROPS = ptk.ShadowRecord.CANVAS
    _RECURSIVE_PROP = ptk.ShadowRecord.RECURSIVE
    #: Softness, a custom prop on a SOURCE object (the panel's Softness
    #: control): the diameter the shadow gives the source, in world units --
    #: for a sun its angular diameter in DEGREES -- overriding the light's
    #: own physical size (:meth:`source_size`). Absent = physical.
    SOFTNESS_ATTR = "shadowSoftness"
    # Follow Source's state: the event owner, and the watched nodes' last
    # world matrices (name -> tuple).
    _AUTO_OWNER = "ShadowRig.auto_recalculate"
    _auto_watched: dict = {}
    _MATERIAL_OPACITY_PATH = 'nodes["opacity"].outputs[0].default_value'
    _TYPE_PROP = ptk.ShadowRecord.TYPE
    #: The map's bearing frame in FBX / glTF axes (right-handed Y-up), the
    #: contract's ``frame_a`` / ``frame_b``: the contact's local +X and the
    #: axis bearings increase toward. **The one place the twins differ by
    #: axis.** The frame is the contact's own local frame, so both DCCs mean
    #: "local +X, then the horizontal axis 90 deg from it" — but the vectors
    #: are written in the EXPORTER's axes: Maya's local +Z exports as FBX +Z,
    #: while Blender's exporter maps local +Y to FBX -Z, so the same rotation
    #: is ``(0, 0, -1)`` here (``pythontk/docs/reference/formats/shadow_planes.md``).
    HORIZON_FRAME = ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0))
    # The plane mesh is built at unit size, so a baked scale reads as the
    # canvas extent in world units.
    PLANE_SIZE = 1.0
    # Driven intermediates of the model: level 1 on the rig group, level 2 on
    # the contact empty (see the module docstring on why two IDs).
    _GROUP_PROPS = (
        "sr_Lz",
        "sr_kb",
        "sr_kt",
        "sr_reach",
        "sr_ux",
        "sr_uy",
        "sr_Sx",
        "sr_Sy",
    )
    _CONTACT_PROPS = ("sr_len", "sr_wid", "sr_cu", "sr_cw", "sr_clen")
    # Short driver-variable names for the plane's stamps.
    _PLANE_VARS = {
        "gh": "groundHeight",
        "lim": "maxStretch",
        "objH": "objectHeight",
        "r": "footprintRadius",
        "size": "basePlaneSize",
        "u0": "canvasU0",
        "u1": "canvasU1",
        "w0": "canvasW0",
        "w1": "canvasW1",
        "i": "shadowIntensity",
        "pw": "falloffPower",
        "fh": "fadeHeight",
    }

    def __init__(
        self,
        targets=None,
        ground_height=0.0,
        mode="orbit",
        source_name=None,
        name_base=None,
    ):
        super().__init__()
        objs = ptk.make_iterable(targets) if targets is not None else []
        self.targets = [o for o in (RigUtils.resolve_object(t) for t in objs) if o]
        self.ground_height = float(ground_height)
        self.mode = self._resolve_mode(mode)

        self.light = None
        self.contact = None
        self.shadow_plane = None
        self.image = None
        self.texture_path = None
        self.group = None
        self.plane_size = self.PLANE_SIZE
        self.object_height = 0.0
        self.footprint_radius = 0.0
        self.canvas = None  # (u0, u1, w0, w1) fractions, once rasterized
        self.rig_type = self.RIG_TYPES[0]
        self.horizon_path = None  # the horizon map PNG, once baked

        if name_base is not None:
            # Re-attaching to an existing rig: the base is the plane's own and
            # must not be uniquified against itself.
            self._name_base = str(name_base)
            return

        # Every rig object, material, image and texture file is named off this
        # base (``ptk.ShadowRecord.rig_base``).
        import bpy

        self._name_base = ptk.ShadowRecord.rig_base(
            [target.name for target in self.targets],
            str(getattr(source_name, "name", source_name) or ""),
            lambda name: bpy.data.objects.get(name) is not None,
        )

    @property
    def material(self):
        """The material the plane wears now; None before it wears one."""
        return next(iter(self._worn(self.shadow_plane)), None) if self.shadow_plane else None

    @classmethod
    def _resolve_mode(cls, mode):
        """The live mode for *mode*: one of :attr:`MODES`, else ``"orbit"``."""
        mode = str(mode or "orbit").lower()
        return mode if mode in cls.MODES else "orbit"

    # ------------------------------------------------------------------ handles
    @staticmethod
    def has_mesh_geometry(obj, recursive=True):
        """Does *obj* carry (or, with *recursive*, contain) mesh geometry a
        shadow can be cast from? False for lights, empties, empty groups."""
        obj = RigUtils.resolve_object(obj)
        if obj is None:
            return False
        if obj.type == "MESH":
            return True
        return bool(recursive) and any(c.type == "MESH" for c in obj.children_recursive)

    def _contact_parent(self):
        """Where the contact hangs (mirror of mayatk's): on what moves EVERY
        target with it -- the targets' lowest common ancestor (a parent they
        share, or the target the others hang under; a single target itself)
        -- or None when they share nothing, and :meth:`create` puts it in the
        rig's own group at the world origin. Under the first target, the
        set's frame followed one member of it."""
        chains = []
        for target in self.targets:
            chain, node = [], target
            while node is not None:
                chain.append(node)
                node = node.parent
            chains.append(chain[::-1])  # root first
        common = None
        for level in zip(*chains):
            if any(n.name != level[0].name for n in level):
                break
            common = level[0]
        return common

    def create_contact_locator(self):
        """Empty at the footprint's lowest point (min-Z), hung on :meth:`_contact_parent`,
        named ``<base>_contact_loc`` as mayatk's locator is: the ``shadows`` record
        names it, and one scene's record names one contact from either DCC."""
        loc, _radius, _height = self._footprint()
        self.contact = RigUtils.create_locator(
            f"{self._name_base}{self._CONTACT_SUFFIX}",
            location=loc,
            display_type="PLAIN_AXES",
            size=0.2,
        )
        parent = self._contact_parent()
        if parent is not None:
            RigUtils.parent_keep_transform(self.contact, parent)
        return self.contact

    def _independent_movers(self):
        """The targets keyed to move relative to the contact: a transform
        fcurve on the target, or on an ancestor below the contact's parent
        (mirror of mayatk's). A Combined rig's map and anchor follow the
        contact alone, so at runtime their shadows stay where they were drawn."""
        import blendertk as btk

        stop = self.contact.parent if self.contact is not None else None
        channels = ("location", "rotation_euler", "rotation_quaternion", "scale")
        movers = []
        for target in self.targets:
            node = target
            while node is not None and (stop is None or node.name != stop.name):
                if any(
                    f.data_path in channels for f in btk.AnimUtils.get_fcurves([node])
                ):
                    movers.append(target)
                    break
                node = node.parent
        return movers

    @classmethod
    def ensure_source(cls, source_name=ShadowRigBase.DEFAULT_SOURCE_NAME, position=None, targets=None):
        """The object named *source_name*, created as an Empty if absent: at
        *position*, else above *targets* (:meth:`source_position`), else at
        :attr:`DEFAULT_SOURCE_POSITION`. An existing source is never moved.

        Any object is a valid source — the drivers read its world position —
        so a light (e.g. one built by ``LightUtils.lights_from_geometry``)
        resolves here as-is; a ``SUN`` light is projected along its direction
        instead. The panel calls this at preview enable, OUTSIDE the
        preview's datablock snapshot, so a source the user then positions
        survives every refresh and the commit (built inside the pass it was
        purged and recreated at the default position on each).
        """
        import bpy

        if not isinstance(source_name, str) and source_name is not None:
            return source_name  # an object
        source_name = str(source_name or cls.DEFAULT_SOURCE_NAME)
        existing = bpy.data.objects.get(source_name)
        if existing is not None:
            return existing
        if position is None:
            position = cls.source_position(targets) if targets else cls.DEFAULT_SOURCE_POSITION
        return RigUtils.create_locator(
            source_name, location=position, display_type="SPHERE", size=1.0
        )

    @classmethod
    def source_position(cls, objects, sources=None, recursive=True) -> tuple:
        """Where a new source stands for *objects*: above the shadow casters
        among them (:meth:`shadow_targets`, as Preview builds from: names
        resolved, a light or Empty left out), measured as a rig measures them
        (:meth:`_mesh_bounds`: a group by its meshes), at a key light's angle
        and as far out as they are large (Z up;
        ``ptk.ShadowProjection.default_source``). :attr:`DEFAULT_SOURCE_POSITION`
        where nothing casts.

        Parameters:
            objects: A selection: objects or their names.
            sources: The source names a selection may hold (never casters).
            recursive: Whether a group's descendants cast (Include Children).
        """
        try:
            targets = cls.shadow_targets(list(ptk.make_iterable(objects or [])), sources, recursive)
            low, high = cls._mesh_bounds(targets)
            return ptk.ShadowProjection.default_source(low, high, up=2)
        except ValueError:
            return cls.DEFAULT_SOURCE_POSITION

    def get_or_create_shadow_source(
        self, position=None, source_name=ShadowRigBase.DEFAULT_SOURCE_NAME
    ):
        """Bind this rig to :meth:`ensure_source`'s object for *source_name*
        (*position* ``None``: above the rig's targets)."""
        self.light = self.ensure_source(source_name, position, targets=self.targets)
        return self.light

    @staticmethod
    def source_is_directional(obj):
        """Is *obj* projected along its direction (a ``SUN`` light) rather than
        from its position?"""
        obj = RigUtils.resolve_object(obj)
        return (
            obj is not None
            and obj.type == "LIGHT"
            and getattr(obj.data, "type", None) == "SUN"
        )

    def _source_ray(self):
        """``(position, direction)`` of the source in world space — one of the
        two is None: a sun shines along its world -Z axis, any other object
        casts from where it sits."""
        if self.light is None:
            raise ValueError("The shadow source is missing.")
        mw = self.light.matrix_world
        if self.source_is_directional(self.light):
            d = -(mw.col[2].xyz)
            if d.length < 1e-12:
                return None, (0.0, 0.0, -1.0)
            d.normalize()
            return None, (float(d.x), float(d.y), float(d.z))
        t = mw.translation
        return (float(t.x), float(t.y), float(t.z)), None

    @classmethod
    def source_size(cls, source):
        """The size the shadow gives *source*, the penumbra's cause: its
        Softness when set (:attr:`SOFTNESS_ATTR`; degrees become radians for
        a sun), else its physical size -- a sun's angular diameter (radians),
        an area light's world diameter (its size x world scale), a point/spot
        light's soft radius x2; 0 (sharp) for an empty (mirror of mayatk's)."""
        if source is None:
            return 0.0
        directional = cls.source_is_directional(source)
        softness = cls.source_softness(source)
        if softness is not None:
            return math.radians(softness) if directional else softness
        if source.type != "LIGHT":
            return 0.0
        data = source.data
        if data.type == "SUN":
            return float(data.angle)
        if data.type == "AREA":
            sx, sy, _ = source.matrix_world.to_scale()
            w = float(data.size)
            h = float(
                data.size_y if data.shape in ("RECTANGLE", "ELLIPSE") else data.size
            )
            return 0.5 * (w * abs(sx) + h * abs(sy))
        return 2.0 * float(getattr(data, "shadow_soft_size", 0.0))

    def _source_size(self):
        return self.source_size(self.light)

    @classmethod
    def source_softness(cls, source):
        """The Softness set on *source* -- world units, degrees for a sun --
        or None when it carries none (its physical size applies)."""
        if source is None or source.get(cls.SOFTNESS_ATTR) is None:
            return None
        return max(float(source.get(cls.SOFTNESS_ATTR)), 0.0)

    @classmethod
    def set_source_softness(cls, source, value):
        """Give *source* a Softness (added on first use; 0 = sharp) and
        return the shadow planes it lights -- the ones to Recalculate so
        their penumbra and stamps follow.

        Raises:
            ValueError: *source* is not an object in the file.
        """
        import bpy

        try:
            missing = source is None or bpy.data.objects.get(source.name) is None
        except ReferenceError:  # a deleted object's stale Python handle
            missing = True
        if missing:
            raise ValueError(f"Shadow source not found: {source!r}")
        RigUtils.ensure_custom_prop(source, cls.SOFTNESS_ATTR, 0.0, 0.0)
        source[cls.SOFTNESS_ATTR] = max(float(value), 0.0)
        source.update_tag()
        return cls.planes_lit_by(source)

    @classmethod
    def planes_lit_by(cls, source):
        """The shadow planes whose stamped source is *source*."""
        if source is None:
            return []
        return [
            plane
            for plane in cls.find_shadow_planes()
            if cls._rig_links(plane)[1] is not None
            and cls._rig_links(plane)[1].name == source.name
        ]

    # ------------------------------------------------------------- the panel's readings
    @classmethod
    def find_source(cls, name):
        """The existing object named *name*, or None: nothing by that name yet
        (:meth:`ensure_source` creates one), or no Blender to look in (mirror of mayatk's,
        the transform's long name there)."""
        try:
            import bpy
        except ImportError:  # no Blender: no scene (a plain-Python panel load)
            return None
        return bpy.data.objects.get(str(name)) if name else None

    @classmethod
    def shadow_targets(cls, objects, sources=None, recursive=True):
        """The shadow casters among *objects* -- mesh-bearing objects that are not one of
        the *sources* (a light or Empty in a selection is the source, never a target):
        what tentacle's Shadow Rig panel builds from (mirror of mayatk's).

        Parameters:
            objects (list): Objects or their names.
            sources (list/None): The source names; default :attr:`DEFAULT_SOURCE_NAME`.
            recursive (bool): A parent counts by its descendant meshes (Include Children).

        Returns:
            list: The target objects, in order.

        Raises:
            ValueError: Nothing in *objects* can cast a shadow (one line: the Preview
                shows an error's first line).
        """
        names = {str(s) for s in (sources or [cls.DEFAULT_SOURCE_NAME])}
        objs = [RigUtils.resolve_object(o) for o in objects or []]
        targets, rejected = [], []
        for obj in objs:
            if obj is None or obj.name in names or obj.type == "LIGHT":
                continue
            if cls.has_mesh_geometry(obj, recursive):
                if obj not in targets:
                    targets.append(obj)
            else:
                rejected.append(obj.name)
        if targets:
            return targets
        reasons = []
        if rejected:
            reasons.append("not mesh geometry: " + ", ".join(rejected[:6]))
        if objs and all(
            o is not None and (o.name in names or o.type == "LIGHT") for o in objs
        ):
            reasons.append("the selection is the shadow source itself")
        if not recursive:
            reasons.append("Include Children is off")
        raise ValueError(
            "Select the mesh(es) to cast a shadow from"
            + (" -- " + "; ".join(reasons) if reasons else "")
            + "."
        )

    @staticmethod
    def source_selection():
        """The selection read as shadow sources (the panel's Source From Selection):
        ``(names, fixtures)`` -- mirror of mayatk's, where selected faces are the fixture.
        A mesh in Edit Mode is a fixture -- a luminaire whose real area light should be the
        source (``LightUtils.lights_from_geometry`` builds it): those meshes come back as
        *fixtures*, with no names. Otherwise *names* are the selected objects' names."""
        from blendertk.core_utils._core_utils import CoreUtils

        sel = [o for o in CoreUtils.selected_objects() if o is not None]
        fixtures = [o for o in sel if o.type == "MESH" and o.mode == "EDIT"]
        if fixtures:
            return [], fixtures
        return [o.name for o in sel], []

    # ------------------------------------------------------------------ measure
    def _world_bounds(self):
        """``(min_xyz, max_xyz)`` world AABB over the targets **and their descendant geometry**
        (Maya's ``exactWorldBoundingBox`` includes descendants regardless of the silhouette's
        recursive flag — so a group/empty parent gets a footprint from its mesh children, not the
        empty's meaningless unit ``bound_box``). Measured on the EVALUATED depsgraph: Maya's
        bbox is post-deformation and the silhouette gather already reads evaluated meshes, so a
        modifier (array/mirror/subsurf) must widen the footprint and contact the same way it
        widens the silhouette."""
        return self._mesh_bounds(self.targets)

    @staticmethod
    def _mesh_bounds(targets):
        """:meth:`_world_bounds` for *targets*: ``(min_xyz, max_xyz)`` over them
        and their descendant geometry, evaluated, empties left out."""
        from mathutils import Vector

        from blendertk.core_utils._core_utils import CoreUtils

        deps = CoreUtils._evaluated_depsgraph()  # the window layer's
        objs = []
        for o in targets:
            objs.append(o)
            objs.extend(o.children_recursive)
        pts = []
        for o in objs:
            if (
                o is None or o.type == "EMPTY"
            ):  # an empty's bound_box is a unit cube → skip
                continue
            ev = o.evaluated_get(deps)
            for corner in ev.bound_box:
                pts.append(ev.matrix_world @ Vector(corner))
        if not pts:
            return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
        lo = tuple(min(p[i] for p in pts) for i in range(3))
        hi = tuple(max(p[i] for p in pts) for i in range(3))
        return lo, hi

    def _footprint(self):
        """``(contact, radius, height)`` of the targets as they stand
        (``ptk.ShadowProjection.footprint``)."""
        return ptk.ShadowProjection.footprint(*self._world_bounds(), up=2)

    def _measure_targets(self):
        """Stamp ``object_height`` / ``footprint_radius`` from the targets' world bounds
        (the bounding cylinder the model projects), and return where its base stands: the
        contact's place."""
        contact, self.footprint_radius, self.object_height = self._footprint()
        return contact

    def _contact_point(self):
        """The contact empty's world position (the model's base centre), or the measured
        footprint centre on the targets' underside before it exists."""
        if self.contact is not None:
            t = self.contact.matrix_world.translation
            return (float(t.x), float(t.y), float(t.z))
        return self._footprint()[0]

    def _max_stretch(self):
        """The plane's ``maxStretch`` (the reach cap, in object heights)."""
        if (
            self.shadow_plane is not None
            and self.shadow_plane.get("maxStretch") is not None
        ):
            return float(self.shadow_plane["maxStretch"])
        return ptk.ShadowProjection.DEFAULT_MAX_STRETCH

    def current_model(self):
        """The projection model at the source's CURRENT position, for the stamped
        measurements — what the drivers evaluate right now."""
        position, direction = self._source_ray()
        return ptk.ShadowProjection.model(
            self._contact_point(),
            position,
            self.ground_height,
            self.footprint_radius,
            self.object_height,
            up=2,
            direction=direction,
            max_stretch=self._max_stretch(),
        )

    def _source_bearing(self):
        """``(bearing, distance)`` of the source from the contact now, in the contact's own
        frame (``ptk.ShadowProjection.source_bearing``)."""
        position, direction = self._source_ray()
        return ptk.ShadowProjection.source_bearing(
            self._contact_point(),
            position,
            direction=direction,
            frame=self._contact_frame().T,
            up=2,
        )

    # ------------------------------------------------------------------ plane
    def create_shadow_plane(self):
        """Create the unit quad on the XY ground (normal +Z), centred at the footprint, with
        the keyable shadow props (``shadowIntensity`` / ``falloffPower`` / ``maxStretch`` /
        ``fadeHeight`` / ``groundHeight`` / ``opacity``) + the measured constants and canvas
        stamps the drivers read (``basePlaneSize`` / ``objectHeight`` / ``footprintRadius`` /
        ``canvasU0..W1``) and the silhouette bearing stamp."""
        if not self.targets:
            raise ValueError("Target object(s) required")

        cx, cy, _ = self._measure_targets()
        self.plane_size = self.PLANE_SIZE

        self.shadow_plane = self._build_plane(
            f"{self._name_base}_shadow", self.plane_size, "center"
        )
        self.shadow_plane.location = (cx, cy, self.ground_height + self._ground_lift())

        p = self.shadow_plane
        dials = ptk.ShadowRecord.dials(self.object_height)
        for prop, (value, least, most) in dials.items():
            RigUtils.ensure_custom_prop(p, prop, value, least, most)
        # The fade channel (Maya's RenderOpacity preset: keyable, 0..1).
        RigUtils.ensure_custom_prop(p, self.OPACITY_ATTR, 1.0, 0.0, 1.0)
        # World Z of the ground — a prop the drivers read, not a literal.
        RigUtils.ensure_custom_prop(p, "groundHeight", self.ground_height)
        # Measured constants are read live by the drivers; always (re)stamp to this build's values.
        RigUtils.ensure_custom_prop(p, "basePlaneSize", self.plane_size, 0.0)
        RigUtils.ensure_custom_prop(p, "objectHeight", self.object_height, 0.0)
        RigUtils.ensure_custom_prop(p, "footprintRadius", self.footprint_radius, 0.0)
        for prop, dv in zip(self._CANVAS_PROPS, ptk.ShadowConformance.CANVAS):
            RigUtils.ensure_custom_prop(p, prop, dv)
        for prop in self._BEARING_PROPS:
            RigUtils.ensure_custom_prop(p, prop, 0.0)
        RigUtils.ensure_custom_prop(p, self._DISTANCE_PROP, 0.0, 0.0)
        RigUtils.ensure_custom_prop(p, "sourceSize", 0.0, 0.0)
        # The rig type (the record's ``type``) and the runtime-placement flag.
        p[self._TYPE_PROP] = self.rig_type
        RigUtils.ensure_custom_prop(p, self.FOLLOW_ATTR, 1, 0, 1)
        p["groundHeight"] = self.ground_height
        p["basePlaneSize"] = self.plane_size
        p["objectHeight"] = self.object_height
        p["footprintRadius"] = self.footprint_radius
        p[self._RECURSIVE_PROP] = True
        return p

    @staticmethod
    def _build_plane(name, size, origin="center"):
        """A single-quad XY plane mesh (4 verts, full 0-1 UV) — no ``bpy.ops`` (so it is
        context-free / preview-safe). ``origin='center'`` centres the verts (the canvas centre
        is what the drivers place); ``origin='edge'`` puts the origin on the -Y edge. ``V = 0``
        lies on the local -Y edge — the light-side edge of the rasterized canvas, which
        Blender's bottom-up pixel rows put there — and ``U = 0`` on the local -X edge."""
        import bpy

        r = size * 0.5
        y0, y1 = (0.0, size) if origin == "edge" else (-r, r)
        me = bpy.data.meshes.new(f"{name}_mesh")
        verts = [(-r, y0, 0.0), (r, y0, 0.0), (r, y1, 0.0), (-r, y1, 0.0)]
        me.from_pydata(verts, [], [(0, 1, 2, 3)])
        me.update()
        uv = me.uv_layers.new(name="UVMap")
        for i, co in enumerate(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
            uv.data[i].uv = co
        obj = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(obj)
        return obj

    # ------------------------------------------------------------------ silhouette
    def _stamp_bearing(self, recursive):
        """Record where the source stands as the silhouette is rasterized from
        it (:meth:`_source_bearing`), and the descendant flag."""
        p = self.shadow_plane
        if p is None:
            return
        bearing, distance = self._source_bearing()
        drawn = {self._DISTANCE_PROP: distance, self._RECURSIVE_PROP: bool(recursive)}
        self.HOST.stamp(p, {**dict(zip(self._BEARING_PROPS, bearing)), **drawn})
        p.update_tag()

    def _layout(self):
        """Where each target stands in the contact's frame
        (``ptk.ShadowProjection.layout_key``): what the silhouette and the map
        were drawn of (:attr:`_LAYOUT_PROP`). ``""`` while the contact is
        scaled to nothing (a set popping in from scale 0), when the layout is
        unknowable: the stale check runs from Follow Source's handler, where it
        must not raise."""
        import numpy as np

        inverse = ptk.ShadowProjection.frame_inverse(self._contact_frame(), up=2)
        if inverse is None:
            return ""
        return ptk.ShadowProjection.layout_key(
            inverse @ np.array(target.matrix_world, dtype=float)
            for target in self.targets
        )

    def _stamp_layout(self):
        if self.shadow_plane is not None:
            self.HOST.stamp(self.shadow_plane, {self._LAYOUT_PROP: self._layout()})

    def _refit_layout(self):
        """A Combined rig whose members moved apart: the contact back on the
        set's base, the bounding cylinder re-measured and restamped, so the
        one frame and the one model describe the set as it stands."""
        base = self._measure_targets()
        if self.contact is not None:
            m = self.contact.matrix_world.copy()
            m.translation = base
            self.contact.matrix_world = m
        p = self.shadow_plane
        size = {"objectHeight": self.object_height, "footprintRadius": self.footprint_radius}
        self.HOST.stamp(p, {name: float(value) for name, value in size.items()})
        # the drivers read these props: the depsgraph does not watch the write
        p.update_tag()

    def _stamp_canvas(self, fractions, source_size):
        """Record the canvas fractions the PNG covers (the drivers re-place the plane from
        them) and the source size drawn into it."""
        self.canvas = tuple(float(f) for f in fractions)
        p = self.shadow_plane
        if p is None:
            return
        canvas = dict(zip(self._CANVAS_PROPS, self.canvas))
        self.HOST.stamp(p, {**canvas, "sourceSize": float(source_size)})
        # A restamp must reach the drivers reading these props (the
        # depsgraph does not watch ID-property writes on its own).
        p.update_tag()

    def create_silhouette_texture(
        self,
        size=512,
        *,
        recursive=True,
        path=None,
        refit=True,
        source_size=None,
        uniform_alpha=True,
        falloff_power=0.8,
        vertical_weight=0.3,
        blur_amount=1.0,
    ):
        """Rasterize the targets' shadow — their evaluated geometry projected onto the ground
        through the source — via ``pythontk.ImgUtils.rasterize_shadow``, and load it as a
        reusable image datablock. The silhouette is always the projection (mirror of mayatk's).

        ``path`` overwrites a rig's existing PNG in place (:meth:`refresh_silhouette`) so the
        image datablock and the engine join key stay valid. ``refit`` fits the canvas to the new
        projection and restamps the plane (a live rig); False draws into the canvas the stamped
        fractions denote at the source's current position (a baked plane, whose keys already
        place it there). ``source_size`` overrides the size read off the source (a sun's angular
        diameter in radians, otherwise world units).
        """
        meshes = self._gather_world_meshes(recursive)
        if not meshes:
            raise ValueError("No mesh geometry found on the target(s).")
        if not self.object_height or not self.footprint_radius:
            self._measure_targets()

        position, direction = self._source_ray()
        if source_size is None:
            source_size = self._source_size()
        canvas = None
        if not refit and self.canvas is not None:
            canvas = self.current_model().rect(self.canvas)
        # The canvas is measured in the frame the DRIVERS place the plane in —
        # the contact empty and the stamped constants — not one the raster
        # would re-derive from the meshes (a rotated target moves the two apart).
        arr, raster = ptk.ImgUtils.rasterize_shadow(
            meshes,
            position,
            self.ground_height,
            size=size,
            up=2,
            direction=direction,
            source_size=source_size,
            max_stretch=self._max_stretch(),
            canvas=canvas,
            contact=self._contact_point(),
            radius=self.footprint_radius,
            height=self.object_height,
            uniform_alpha=uniform_alpha,
            falloff_power=falloff_power,
            vertical_weight=vertical_weight,
            blur_amount=blur_amount,
        )

        # Never over another file's map of the name (_free_path).
        name = ptk.ShadowAtlas.KINDS["projected"].file_name(self._name_base)
        self.texture_path = str(path or self._free_path(name, owners=[self.shadow_plane]))
        # Row 0 of the array is the light-side edge: the image's bottom row, so it
        # lands on V = 0 — the plane's local -Y (near) edge.
        self.image = self._save_map(
            self.texture_path, arr[::-1], f"{self._name_base}_shadow", [self.shadow_plane]
        )
        # A refresh that does not refit drew into the canvas the plane's
        # stamp denotes; keep that stamp rather than the raster's round trip
        # of it, which a collapsed canvas (a source below the head) cannot
        # re-derive.
        keep = self.canvas if (not refit and self.canvas is not None) else None
        self._stamp_canvas(keep or raster.fractions, source_size)
        self._stamp_bearing(recursive)
        self._stamp_layout()
        return self.texture_path

    def _gather_world_meshes(self, recursive):
        """``[(points, tris)]`` world-space arrays for every target mesh (evaluated depsgraph)."""
        import numpy as np

        from blendertk.core_utils._core_utils import CoreUtils

        deps = CoreUtils._evaluated_depsgraph()  # the window layer's
        objs = []
        for t in self.targets:
            objs.append(t)
            if recursive:
                objs.extend(c for c in t.children_recursive)
        seen, out = set(), []
        for o in objs:
            if o is None or o.type != "MESH" or o.name in seen:
                continue
            seen.add(o.name)
            ev = o.evaluated_get(deps)
            me = ev.to_mesh()
            try:
                n = len(me.vertices)
                if not n:
                    continue
                # float32: foreach_get's fast path needs the property's own
                # format; column_stack widens to float64 below.
                co = np.empty(n * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                local = np.column_stack([co.reshape(-1, 3), np.ones(n)])
                world = (local @ np.array(o.matrix_world, dtype=np.float64).T)[:, :3]
                me.calc_loop_triangles()
                m = len(me.loop_triangles)
                if not m:
                    continue
                tri = np.empty(m * 3, dtype=np.int64)
                me.loop_triangles.foreach_get("vertices", tri)
                out.append((world, tri.reshape(-1, 3)))
            finally:
                ev.to_mesh_clear()
        return out

    @staticmethod
    def default_texture_dir():
        """Where a rig's maps go when no path names one: the open file's project
        texture folder (``DataNodes.scene_source_images_dir``; the same folder
        mayatk writes for a scene in that project). Never a temp folder: a
        saved .blend would reference a file the temp sweep deletes.
        Mirror of mayatk's.

        Raises:
            ValueError: The file has no project (unsaved, no workspace set).
        """
        from blendertk.node_utils.data_nodes import DataNodes

        d = DataNodes.scene_source_images_dir()
        if not d:
            raise ValueError(
                "the file has no project to write its maps into; save the .blend or set "
                "a workspace"
            )
        return d

    # ------------------------------------------------------------------ image IO
    # mayatk reads and writes the rig's PNGs with PIL; blendertk has no such
    # dependency and goes through ``bpy.data.images`` — one datablock per file,
    # so the material samples exactly what was written and a rewrite reaches
    # the viewport without a reload.
    @classmethod
    def _shows(cls, image, path):
        """Whether *image* is this file's datablock of the image at *path*, a
        library's left out."""
        import bpy

        if image.library is not None or not image.filepath_raw:
            return False
        return cls._spelled(bpy.path.abspath(image.filepath_raw)) == cls._spelled(path)

    @classmethod
    def _images_at(cls, path):
        """This file's datablocks of the image at *path*."""
        import bpy

        return [img for img in bpy.data.images if cls._shows(img, path)]

    @classmethod
    def _image_at(cls, path):
        """The datablock the rig writes and shows the image at *path* through,
        or None: of several, the one called as the file is, which is asked
        first (a preview asks on every redraw)."""
        import bpy

        stem = os.path.splitext(os.path.basename(path))[0]
        called = bpy.data.images.get((stem, None))
        if called is not None and cls._shows(called, path):
            return called
        return next(iter(cls._images_at(path)), None)

    @staticmethod
    def _held_path(path):
        """*path* as an image holds it: relative to the saved file where both lie in
        one project, so that they move together."""
        from blendertk.node_utils.data_nodes import DataNodes

        root = DataNodes.project_root()
        within = root and ptk.FileUtils.is_under(path, root)
        return DataNodes._blend_relpath(path) if within else path

    @classmethod
    def _loaded_image(cls, path):
        """:meth:`_image_at`, read from disk where no datablock holds it; None
        where the file is missing or no image."""
        import bpy

        image = cls._image_at(path)
        if image is None and os.path.exists(path):
            with contextlib.suppress(RuntimeError):  # not an image
                image = bpy.data.images.load(cls._held_path(path))
                image.colorspace_settings.name = "Non-Color"  # data, not color
        return image

    @classmethod
    def _save_image(cls, name, arr, path, *, flip=False, author=""):
        """Write the ``(h, w, 4)`` uint8 array *arr* to *path* through its
        ``bpy.data.images`` datablock, and return the datablock: the one that
        shows *path* already, whatever it is called (a plane renamed since keeps
        its files), else a new one called *name* -- never the one of that name
        that shows another image, which is another rig's.

        The file is written whole beside its place and then put there, and only
        then does the new datablock take over the users of the one it replaces
        (the rig's image node), so one that cannot be written leaves both the
        file and the scene as they were. Blender's pixel buffer runs BOTTOM-up:
        ``flip=False`` lays row 0 of *arr* on the image's ``V = 0`` edge (the
        silhouette's light-side edge), ``flip=True`` writes *arr* top-down so
        the saved PNG's TOP row is row 0 — what the horizon map's contract
        pins (the map's row 0, the frame's ``b0`` edge, on the top row) and
        what the atlas' top-down pixel rects assume. ``Non-Color``: the maps are DATA (cotangents, occupancy
        bits, a coverage alpha), so the sRGB transform ``Image.pixels`` would
        otherwise apply must not touch them; the silhouette's RGB is black
        either way. *author* is stated in the file (``ShadowImages.signed``).

        Raises:
            OSError: The file cannot be written (a read-only folder, a locked file).
        """
        import numpy as np
        import bpy

        arr, path = np.asarray(arr), str(path)
        old = cls._image_at(path)
        name = old.name if old is not None else name
        img = bpy.data.images.new(name, int(arr.shape[1]), int(arr.shape[0]), alpha=True)
        # BEFORE the pixel write — the transform is applied on assignment.
        img.colorspace_settings.name = "Non-Color"
        buf = arr[::-1] if flip else arr
        img.pixels.foreach_set((np.asarray(buf, dtype=np.float32) / 255.0).ravel())
        img.update()
        img.file_format = "PNG"

        def write(part):
            img.filepath_raw = part
            img.save()
            with open(part, "r+b") as file:
                data = ShadowImages.signed(file.read(), author)
                file.seek(0)
                file.write(data)

        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            ptk.FileUtils.atomic_write(path, write)
        except (OSError, RuntimeError) as error:
            bpy.data.images.remove(img)
            raise OSError(f"{path} was not written: {error}") from error
        img.filepath_raw = cls._held_path(path)
        if old is not None:
            old.user_remap(img)
            bpy.data.images.remove(old)
            img.name = name
        return img

    # ------------------------------------------------------------------ material (unlit transparent)
    def create_material(self):
        """Unlit black Emission mixed with a Transparent BSDF by ``tex.alpha × opacity`` (opacity a
        driven Value node), plus the exporters' inactive output (:meth:`_add_export_output`).
        One of the name that nothing wears is reused, so a rebuild orphans none; another
        rig's, renamed since, is never taken."""
        import bpy

        if self.image is None:
            raise ValueError("Texture not created yet")

        from blendertk.mat_utils._mat_utils import MatUtils

        mat_name = f"{self._name_base}_shadow_mat"
        mat = bpy.data.materials.get((mat_name, None))
        if mat is None or (mat.users and mat not in self._worn(self.shadow_plane)):
            mat = bpy.data.materials.new(mat_name)
        nt = MatUtils.get_node_tree(mat, create=True)
        nt.nodes.clear()

        out = nt.nodes.new("ShaderNodeOutputMaterial")
        mix = nt.nodes.new("ShaderNodeMixShader")
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        emis = nt.nodes.new("ShaderNodeEmission")
        emis.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)  # black shadow
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.name = "shadow_tex"
        tex.image = self.image
        opacity = nt.nodes.new("ShaderNodeValue")
        opacity.name = "opacity"  # nt.nodes.clear() above frees this name → no suffix
        opacity.outputs[0].default_value = 1.0
        mult = nt.nodes.new("ShaderNodeMath")
        mult.operation = "MULTIPLY"

        nt.links.new(tex.outputs["Alpha"], mult.inputs[0])
        nt.links.new(opacity.outputs[0], mult.inputs[1])
        nt.links.new(mult.outputs[0], mix.inputs["Fac"])
        nt.links.new(transp.outputs[0], mix.inputs[1])
        nt.links.new(emis.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs["Surface"])
        self._add_export_output(nt, tex, out)
        self._overlay_display(mat)

        self.shadow_plane.data.materials.clear()
        self.shadow_plane.data.materials.append(mat)
        return mat

    @staticmethod
    def _add_export_output(nt, tex, active):
        """Give a shadow material the exporters' view of its silhouette.

        A Principled BSDF fed *tex*'s colour and alpha, on a second output that
        stays INACTIVE beside *active*, the one Blender renders: the FBX
        exporter and ``MatManifest`` find a material's textures through a
        Principled BSDF only, and without one the FBX carried a bare material
        and the GLB a 0.8-grey quad at the fade's alpha, no silhouette
        (measured 2026-10-16). It reads the render's own image node, never a
        copy, so a re-render or an atlas rebind reaches the export as well. The
        fade is not wired here: the materials record reads it off the active mix
        (``MaterialRecords._opacity_factor``). Shared by the live rig
        (:meth:`create_material`) and a detached plane
        (:meth:`_assign_unlit_texture`).

        Returns:
            The Principled BSDF node.
        """
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        export = nt.nodes.new("ShaderNodeOutputMaterial")
        export.name = export.label = "Export Output"
        nt.links.new(bsdf.outputs[0], export.inputs["Surface"])
        active.is_active_output = True
        export.is_active_output = False
        return bsdf

    @staticmethod
    def _overlay_display(mat):
        """Draw a shadow material over its ground: blended, casting nothing,
        and clear in Solid mode.

        Solid mode (Workbench) draws a material by its viewport color, never
        its map, so the plane, lifted ``ptk.ShadowRecord.GROUND_LIFT`` over its
        ground, was an opaque quad there that hid the floor and z-fought it: a
        camera 50 m out at the viewport's default clip range (0.01 to 1000 m)
        streaked up to a quarter of the plane (measured 2026-12-09). A clear
        viewport color draws nothing there. Material Preview and a render read
        the node graph, and the exporters, as this package runs them, the
        Principled BSDF (:meth:`_add_export_output`), not this color. Shared by
        the live rig (:meth:`create_material`) and a detached plane
        (:meth:`_assign_unlit_texture`).
        """
        mat.surface_render_method = "BLENDED"
        mat.diffuse_color = (0.0, 0.0, 0.0, 0.0)

    # ------------------------------------------------------------------ drivers
    def setup_drivers(self):
        """Build the model's driver chain (group -> contact -> plane) and the material's
        fade driver (the preview, composed over the plane's authored ``opacity``), then
        force one recompile. A rig built before the move has its ``opacity`` mirror
        retired here (:meth:`_retire_mirror`)."""
        if self.group is None or self.contact is None or self.material is None:
            raise ValueError(
                "The rig's group, contact and material must exist before its drivers."
            )
        self._retire_mirror(self.shadow_plane)
        # The fade driver reads it: a rig built before the prop would draw nothing.
        RigUtils.ensure_custom_prop(self.shadow_plane, self.OPACITY_ATTR, 1.0, 0.0, 1.0)
        self._drivers_model()
        # Script-built drivers cache a stale compile until the depsgraph settles + each expression is
        # re-assigned (the shared RigUtils gotcha).
        RigUtils.refresh_drivers(
            [self.group, self.contact, self.shadow_plane, self.material.node_tree]
        )

    def _plane_vars(self, *names):
        """``SINGLE_PROP`` var specs for the plane's stamps by their short driver names."""
        return [(n, self.shadow_plane, f'["{self._PLANE_VARS[n]}"]') for n in names]

    def _level1(self):
        """Level-1 driver set on the group: ``{prop: (expression, transform vars,
        property vars)}`` — the effective source height (for the height fade), the
        base/top projection factors, the reach, the bearing and the anchor, each read
        from primitives only (the source's transform or a sun's ``matrix_world``
        column, the contact's transform, the plane's stamps).

        A positional source is the model verbatim. A sun is the model's far point
        (``ShadowProjection.far_point``: ``D = 1e6 x max(height, 2 x radius, 1e-3)`` back
        along the ray), written in closed forms: with the intermediates stored as
        single-precision properties, ``L_z - C_z`` at a far point and ``dist x (k_top -
        k_base)`` cancel and land 10-20% off, so each term is spelled from ``A = D x m2``
        (the far point's height over the contact) instead -- ``k = (A + e) / A`` and
        ``(A + e) / (A - height)`` (``e = C_z - G``), ``reach = height x |d_h| x (A + e) /
        (m2 x (A - height))`` capped at ``maxStretch`` heights, and ``anchor = C + d_h x e /
        |d_z|``. Exact, so the fade and the placement are the record's own (the
        parallel-projection forms ``k = 1`` this replaced were off by ``height / (D x m2)``,
        3.4e-6 of a grazing sun's fade). ``m0..m2`` are the sun's world Z axis (its
        direction is ``-Z``), so ``d_h = (-m0, -m1)`` and ``|d_z| = m2``. Read as
        ``matrix_world[2][i]``: an RNA path indexes Blender's column-major matrix
        storage (``[column][row]``), the transpose of ``mathutils.Matrix``'s
        ``[row][col]`` — ``[i][2]`` would read each axis's Z component instead.
        """
        L, C = self.light, self.contact
        cv = [("Cx", C, "LOC_X"), ("Cy", C, "LOC_Y"), ("Cz", C, "LOC_Z")]
        pv = self._plane_vars("gh", "lim", "objH")
        if self.source_is_directional(L):
            mv = [(f"m{i}", L, f"matrix_world[2][{i}]") for i in range(3)]
            H = "sqrt(m0**2+m1**2)"  # |d_h|
            # The far point's distance (``1e6``: FAR_FACTOR, spelled short for
            # the 255-character cap) and its height over the contact.
            far = "{:.0e}".format(ptk.ShadowProjection.FAR_FACTOR).replace("e+0", "e")
            D = f"{far}*max(objH,2*r,1e-3)"
            A = f"m2*{D}"
            KB = f"min(max(({A}+Cz-gh)/max({A},1e-4),0),1+lim)"
            dist = f"{D}*{H}"
            sv = mv + self._plane_vars("gh", "lim", "objH", "r")
            return {
                # The far point's height over the contact: the fade's source term.
                "sr_Lz": (f"Cz+{A}", cv, sv),
                "sr_kb": (KB, cv, sv),
                "sr_kt": (
                    f"min(max(({A}+Cz-gh)/max({A}-objH,1e-4),0),"
                    f"min(1+lim,{KB}+lim*objH/max({dist},1e-6)))",
                    cv,
                    sv,
                ),
                "sr_reach": (
                    f"max(0,min(lim*objH,objH*{H}*({A}+Cz-gh)"
                    f"/(max(m2,1e-6)*max({A}-objH,1e-4))))",
                    cv,
                    sv,
                ),
                "sr_ux": (f"-m0/max({H},1e-6)", [], mv),
                "sr_uy": (f"-m1/max({H},1e-6)+max(0,1-{H}*1e6)", [], mv),
                "sr_Sx": ("Cx-m0*(Cz-gh)/max(m2,1e-6)", cv, mv + pv),
                "sr_Sy": ("Cy-m1*(Cz-gh)/max(m2,1e-6)", cv, mv + pv),
            }
        lv = [("Lx", L, "LOC_X"), ("Ly", L, "LOC_Y"), ("Lz", L, "LOC_Z")]
        # k = (L - G) / (L - disk height), each clamped; the top's factor is
        # additionally capped so the reach stays under maxStretch heights.
        KB = "min(max((Lz-gh)/max(Lz-Cz,1e-4),0),1+lim)"
        DIST = "sqrt((Cx-Lx)**2+(Cy-Ly)**2)"
        KT = (
            f"min(max((Lz-gh)/max(Lz-Cz-objH,1e-4),0),"
            f"min(1+lim,{KB}+lim*objH/max({DIST},1e-6)))"
        )
        return {
            "sr_Lz": ("Lz", cv + lv, pv),
            "sr_kb": (KB, cv + lv, pv),
            "sr_kt": (KT, cv + lv, pv),
            "sr_reach": (f"max(0,{DIST}*({KT}-{KB}))", cv + lv, pv),
            # Bearing u (away from the source); straight overhead falls back to +Y.
            "sr_ux": (f"(Cx-Lx)/max({DIST},1e-6)", cv + lv, []),
            "sr_uy": (f"(Cy-Ly)/max({DIST},1e-6)+max(0,1-{DIST}*1e6)", cv + lv, []),
            # Anchor: where the base centre lands on the ground.
            "sr_Sx": (f"Lx+(Cx-Lx)*{KB}", cv + lv, pv),
            "sr_Sy": (f"Ly+(Cy-Ly)*{KB}", cv + lv, pv),
        }

    def _drivers_model(self):
        """The projection model (pythontk ``ShadowProjection.model``) as a driver chain.

        Level 1 (group, :meth:`_level1`): the source height, the base/top projection
        factors, the reach, the bearing and the anchor. Level 2 (contact): the model's
        length and width, and the canvas's centre offsets and length — the canvas's
        far edge is stamped in projected-head radii from where the head lands, its
        near edge as a fraction of that far edge, so the anchor (a grounded target's
        feet) keeps its place in the texture. The plane's channels place the canvas
        from both. Every expression is branchless and under the 255-char cap.
        """
        p, C, g = self.shadow_plane, self.contact, self.group
        for name, (expr, loc_vars, prop_vars) in self._level1().items():
            RigUtils.ensure_custom_prop(g, name, 0.0)
            self._scripted_driver(g, f'["{name}"]', None, expr, loc_vars, prop_vars)

        grp_vars = [(n, g, f'["sr_{n}"]') for n in ("reach", "kb", "kt")]
        level2 = {
            "sr_len": "reach+r*(kt+kb)",
            "sr_wid": "2*r*max(kt,kb)",
            "sr_cu": "0.5*(1+u0)*max(0,reach+u1*r*kt)",
            "sr_cw": "(w0+w1)*r*max(kt,kb)",
            "sr_clen": "max(1e-4,(1-u0)*max(0,reach+u1*r*kt))",
        }
        for name, expr in level2.items():
            RigUtils.ensure_custom_prop(C, name, 0.0)
            self._scripted_driver(
                C,
                f'["{name}"]',
                None,
                expr,
                [],
                grp_vars + self._plane_vars("r", "u0", "u1", "w0", "w1"),
            )

        bearing_vars = [(n, g, f'["sr_{n}"]') for n in ("ux", "uy", "Sx", "Sy")]
        canvas_vars = [
            (n, C, f'["sr_{n}"]') for n in ("cu", "cw", "len", "wid", "clen")
        ]
        # w (the plane's local +X) = (uy, -ux).
        self._scripted_driver(
            p, "location", 0, "Sx+ux*cu+uy*cw", [], bearing_vars + canvas_vars
        )
        self._scripted_driver(
            p, "location", 1, "Sy+uy*cu-ux*cw", [], bearing_vars + canvas_vars
        )
        self._scripted_driver(
            p,
            "location",
            2,
            f"gh+{self._ground_lift():.9g}",
            [],
            self._plane_vars("gh"),
        )
        # R_z(t) sends +Y to (-sin t, cos t): the head (+Y) points along u.
        self._scripted_driver(p, "rotation_euler", 2, "atan2(-ux,uy)", [], bearing_vars)
        self._scripted_driver(
            p,
            "scale",
            0,
            "max(1e-4,(w1-w0)*wid/size)",
            [],
            canvas_vars + self._plane_vars("w0", "w1", "size"),
        )
        self._scripted_driver(
            p,
            "scale",
            1,
            "max(1e-4,clen/size)",
            [],
            canvas_vars + self._plane_vars("size"),
        )
        self.shadow_plane.scale[2] = 1.0
        # The preview fade = elongation falloff x source-height fade x rise fade,
        # times the plane's authored ``opacity`` (mirror of mayatk's fade node). It
        # lives on the material's Value node (a different ID), reading the contact's
        # driven length; the plane's ``opacity``, which the exporter reads, is the
        # authored value, never written here. The source ramps in over the
        # record's ``source_ramp`` (``ptk.ShadowRecord.SOURCE_RAMP``, meters), in
        # the scene's units.
        ramp = ptk.ShadowRecord.SOURCE_RAMP / self.unit_scale()
        self._scripted_driver(
            self.material.node_tree,
            self._MATERIAL_OPACITY_PATH,
            None,
            "op*min(max(i/max(0.001,pow(max(1,len/max(1e-4,2*r)),pw))"
            f"*min(max(Lz-Cz,0)/{ramp:.9g},1)"
            "*min(max(1-max(Cz-gh,0)/max(0.001,fh),0),1),0),1)",
            [("Cz", C, "LOC_Z")],
            [
                ("Lz", g, '["sr_Lz"]'),
                ("len", C, '["sr_len"]'),
                ("op", p, f'["{self.OPACITY_ATTR}"]'),
            ]
            + self._plane_vars("i", "pw", "fh", "gh", "r"),
        )

    @staticmethod
    def _scripted_driver(obj, data_path, index, expression, loc_vars, prop_vars):
        """Build one re-entrant SCRIPTED driver on ``obj.<data_path>[index]`` from
        world-transform + property variables. ``loc_vars``: ``[(name, target,
        transform_type)]``; ``prop_vars``: ``[(name, id_obj, data_path)]``. Returns the fcurve."""
        RigUtils.remove_driver(obj, data_path, index)
        fc = RigUtils._driver_add(obj, data_path, index)
        fc.driver.type = "SCRIPTED"
        for name, tgt, tt in loc_vars:
            RigUtils.add_transform_var(fc, name, tgt, tt)
        for name, idobj, dpath in prop_vars:
            RigUtils.add_prop_var(fc, name, idobj, dpath)
        fc.driver.expression = expression
        return fc

    @staticmethod
    def _worn(plane):
        """The materials *plane* draws with, each once: its mesh's, or its own
        where a slot holds one (a library override's: :meth:`_give_own`)."""
        return [m for m in dict.fromkeys(s.material for s in plane.material_slots) if m]

    @classmethod
    def _fade_materials(cls, plane):
        """*plane*'s materials that draw its fade (a Value node named ``opacity``)."""
        return [
            m
            for m in cls._worn(plane)
            if m.node_tree and m.node_tree.nodes.get("opacity") is not None
        ]

    @classmethod
    def _fade_driver(cls, material):
        """The driver on *material*'s fade Value node, or None."""
        ad = material.node_tree.animation_data
        return next(
            (
                d
                for d in (ad.drivers if ad else ())
                if d.data_path == cls._MATERIAL_OPACITY_PATH
            ),
            None,
        )

    #: A version 2 bake's material fade driver: it follows the plane's
    #: ``opacity`` as is (the bake keyed the fade there); every driver since
    #: composes over it (``op*...``).
    _V2_FOLLOW = "op"

    @classmethod
    def _follows_opacity(cls, plane):
        """Does *plane*'s material draw its ``opacity`` as the fade -- a version 2
        bake's (:attr:`_V2_FOLLOW`; mirror of mayatk's "no fade node")? Then the
        plane's ``opacity`` keys are that bake's fade; on any other plane they
        are the artist's."""
        mat = next(iter(cls._fade_materials(plane)), None)
        driver = cls._fade_driver(mat) if mat is not None else None
        return driver is not None and driver.driver.expression.strip() == cls._V2_FOLLOW

    @classmethod
    def stated_fades(cls):
        """The planes whose keyed ``opacity`` is a version 2 bake's fade, which the
        ``shadows`` record states (mirror of mayatk's): the ``render_effects`` record
        states each as shown, not as fading (``FbxUtils.HOOKS``)."""
        return [plane for plane in cls.find_shadow_planes() if cls._follows_opacity(plane)]

    @classmethod
    def _fade_plug(cls, plane):
        """``(owner, data path)`` the plane's viewport fade lives on: its material's
        fade Value node, which composes the preview over the plane's authored
        ``opacity`` (mirror of mayatk's ``_fade_plug``) -- else the plane's
        ``opacity``: a v2 bake's keyed fade (:meth:`_follows_opacity`), or a
        plane whose material draws no fade."""
        mat = next(iter(cls._fade_materials(plane)), None)
        if mat is None or cls._follows_opacity(plane):
            return (plane, f'["{cls.OPACITY_ATTR}"]')
        return (mat.node_tree, cls._MATERIAL_OPACITY_PATH)

    @staticmethod
    def _set_plug(owner, data_path, value):
        """Write *value* to *owner*'s *data_path* (a custom prop ``["name"]`` or a
        nested RNA path)."""
        head, _, attr = data_path.rpartition(".")
        if not head:
            owner[data_path[2:-2]] = value
        else:
            setattr(owner.path_resolve(head), attr, value)

    @classmethod
    def viewport_fade(cls, plane):
        """The fade the plane's material draws now: its authored ``opacity`` times
        the preview fade (mirror of mayatk's); the plane's ``opacity`` for a plane
        whose material draws none."""
        from blendertk.core_utils._core_utils import CoreUtils

        materials = cls._fade_materials(plane)
        if not materials:
            return float(plane.get(cls.OPACITY_ATTR, 1.0))
        mat = materials[0]
        try:
            mat = mat.evaluated_get(CoreUtils._evaluated_depsgraph())
        except (AttributeError, RuntimeError, ReferenceError):
            pass  # no depsgraph to evaluate in: the original holds the last value
        return float(mat.node_tree.nodes["opacity"].outputs[0].default_value)

    @classmethod
    def _retire_mirror(cls, plane):
        """Drop the driver a rig built before the move put on *plane*'s ``opacity``
        (the preview's mirror, which shipped as its value): the ``opacity`` is the
        authored value again, 1. True when there was one."""
        path = f'["{cls.OPACITY_ATTR}"]'
        ad = plane.animation_data
        if not (ad and any(d.data_path == path for d in ad.drivers)):
            return False
        RigUtils.remove_driver(plane, path, None)
        plane[cls.OPACITY_ATTR] = 1.0
        return True

    @classmethod
    def _hold_fade(cls, plane):
        """The viewport fade of a plane no driver chain drives: its intensity, the
        fade's ceiling (:meth:`bake_planes`), held on the material's Value node and
        composed over the plane's authored ``opacity`` (mirror of mayatk's); a rig
        built before the ``opacity`` prop holds the value on the node itself."""
        held = min(1.0, max(0.0, float(cls.HOST.read(plane, "shadowIntensity", 1.0))))
        path = f'["{cls.OPACITY_ATTR}"]'
        for mat in cls._fade_materials(plane):
            nt = mat.node_tree
            RigUtils.remove_driver(nt, cls._MATERIAL_OPACITY_PATH, None)
            if plane.get(cls.OPACITY_ATTR) is None:
                nt.nodes["opacity"].outputs[0].default_value = held
                continue
            fc = RigUtils._driver_add(nt, cls._MATERIAL_OPACITY_PATH)
            fc.driver.type = "SCRIPTED"
            RigUtils.add_prop_var(fc, "op", plane, path)
            RigUtils.add_prop_var(fc, "i", plane, '["shadowIntensity"]')
            fc.driver.expression = "op*min(max(i,0),1)"
            RigUtils.refresh_drivers([nt])

    @classmethod
    def _strip_drivers(cls, plane):
        """Remove the whole driver chain of *plane*'s rig: the plane's channels (and the
        ``opacity`` mirror of a rig built before the move, its ``opacity`` the authored
        1 again: :meth:`_retire_mirror`), the material's fade driver, the group's and
        contact's intermediates."""
        for path in ("location", "rotation_euler", "scale"):
            for i in range(3):
                RigUtils.remove_driver(plane, path, i)
        cls._retire_mirror(plane)
        for mat in (m for m in cls._worn(plane) if m.node_tree):
            RigUtils.remove_driver(mat.node_tree, cls._MATERIAL_OPACITY_PATH, None)
        group, contact = cls._own_support(plane)
        if group is not None:
            for name in cls._GROUP_PROPS:
                RigUtils.remove_driver(group, f'["{name}"]', None)
        if contact is not None:
            for name in cls._CONTACT_PROPS:
                RigUtils.remove_driver(contact, f'["{name}"]', None)

    @classmethod
    def plane_is_live(cls, plane):
        """Does *plane* still carry its drivers (not baked)?"""
        ad = getattr(plane, "animation_data", None)
        return bool(ad and ad.drivers)

    @classmethod
    def plane_is_baked(cls, plane):
        """Does *plane* carry baked keys (an action) on its channels?"""
        ad = getattr(plane, "animation_data", None)
        return bool(ad and ad.action is not None)

    # ------------------------------------------------------------------ bake
    def bake(self, start=None, end=None):
        """Bake this rig's driven channels to keyframes and remove the drivers (FBX-ready).
        See :meth:`bake_planes`."""
        return self.bake_planes([self.shadow_plane], start=start, end=end)

    @classmethod
    def find_shadow_planes(cls, objects=None):
        """Shadow planes = objects carrying the stamped ``basePlaneSize`` custom prop.
        ``objects`` limits the search (their descendants included, so a selected
        ``*_shadow_grp`` finds its plane); None scans the file -- none without Blender
        (a plain-Python panel load)."""
        try:
            import bpy
        except ImportError:
            return []

        if objects:
            pool = []
            for o in objects:
                o = RigUtils.resolve_object(o)
                if o is None:
                    continue
                try:
                    pool.append(o)
                    pool.extend(o.children_recursive)
                except ReferenceError:
                    continue  # stale ref (already deleted) — mirror Maya's no-op
        else:
            pool = list(bpy.data.objects)
            # What an override of this file stands for is no second plane.
            overrides = [o.override_library for o in pool if o.override_library]
            replaced = {o.reference for o in overrides}
            pool = [o for o in pool if o not in replaced or o.users_scene]
        # Dedup: an overlapping selection (group + its plane child) lists the
        # plane twice — delete_rigs would then hit a removed object (mirror of
        # mayatk's dict.fromkeys).
        out = []
        for o in dict.fromkeys(pool):
            try:
                if o.get("basePlaneSize") is not None:
                    out.append(o)
            except ReferenceError:
                continue
        return out

    @classmethod
    def planes_for_nodes(cls, objects):
        """Shadow planes the given objects touch: the planes themselves (or their
        ``*_shadow_grp``), plus every plane whose stamps lead back to an object — a target,
        the source, the contact empty."""
        planes = cls.find_shadow_planes(objects)
        names = {
            o.name for o in (RigUtils.resolve_object(x) for x in objects or []) if o
        }
        if not names:
            return planes
        found = {p.name for p in planes}
        for plane in cls.find_shadow_planes():
            if plane.name in found:
                continue
            targets, source = cls._rig_links(plane)
            contact = cls._plane_contact(plane)
            group = plane.parent
            if (
                (source is not None and source.name in names)
                or any(t.name in names for t in targets)
                or (contact is not None and contact.name in names)
                or (group is not None and group.name in names)
            ):
                found.add(plane.name)
                planes.append(plane)
        return planes

    @classmethod
    def for_node(cls, obj):
        """The rig *obj* belongs to (a plane, its group, a target, the source, the contact),
        re-attached via :meth:`from_plane`; None when it belongs to none."""
        for plane in cls.planes_for_nodes([obj]):
            rig = cls.from_plane(plane)
            if rig is not None:
                return rig
        return None

    @classmethod
    def for_nodes(cls, objects):
        """Distinct rigs the *objects* touch (see :meth:`for_node`)."""
        rigs = []
        for plane in cls.planes_for_nodes(objects):
            rig = cls.from_plane(plane)
            if rig is not None:
                rigs.append(rig)
        return rigs

    @classmethod
    def bake_planes(cls, planes=None, start=None, end=None):
        """Bake shadow planes' driven transform channels to keyframes and remove the drivers
        so the result exports cleanly to FBX (mirror of mayatk's ``bake_planes``). The baked
        Z rotation is unrolled into a continuous curve (``atan2`` wraps at ±180° when the
        light crosses behind the target).

        The fade is not keyed: every reader evaluates it from the record
        (``ptk.ShadowProjection.fade``), so the plane takes no part in the
        ``render_effects`` record. The baked plane's viewport fade holds at its
        intensity (the fade's ceiling); Unbake restores the live preview.

        Args:
            planes: Shadow plane object(s)/name(s); None bakes every shadow plane in the
                file that still has live drivers.
            start/end: Frame range; defaults to the scene frame range.

        Returns:
            The list of planes that were baked.
        """
        planes = cls.find_shadow_planes(planes)
        baked = []
        for p in planes:
            if cls._linked(p):
                # A linked/overridden rig's drivers can't be stripped from
                # here — bake in the source file instead of half-baking this
                # one (mirror of mayatk's referenced-plane skip).
                cls.logger.warning(f"Skipping linked shadow plane: {p.name}")
                continue
            if not cls.plane_is_live(p):
                continue  # already baked / hand-keyed
            cls._bake_plane(p, start, end)
            baked.append(p)
        if baked:
            cls.refresh_export_metadata()
        return baked

    @classmethod
    def _bake_plane(cls, plane, start=None, end=None):
        """Sample the evaluated (driver-driven) transform per frame, strip the drivers, then
        key the samples — a context-free visual bake (no ``bpy.ops.nla.bake``). The fade is
        held at the plane's intensity, never keyed (:meth:`bake_planes`)."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        scene = bpy.context.scene
        start = int(scene.frame_start if start is None else start)
        end = int(scene.frame_end if end is None else end)

        samples = []
        prev_rz = None
        with CoreUtils.preserved_frame(scene):
            go = CoreUtils.frame_player(scene)
            for f in range(start, end + 1):
                go(f)
                ev = plane.evaluated_get(CoreUtils._evaluated_depsgraph())
                rot = list(ev.rotation_euler)
                # Unroll Z: atan2 wraps at ±pi when the light crosses behind the target,
                # and a keyed -179 -> +179 pair would interpolate as a spin.
                if prev_rz is not None:
                    while rot[2] - prev_rz > math.pi:
                        rot[2] -= 2.0 * math.pi
                    while rot[2] - prev_rz < -math.pi:
                        rot[2] += 2.0 * math.pi
                prev_rz = rot[2]
                samples.append((f, tuple(ev.location), tuple(rot), tuple(ev.scale)))

        if cls.HOST.borrows(plane):
            cls.HOST.give_own(plane)  # the fade it holds is not the first plane's
        cls._strip_drivers(plane)

        for f, loc, rot, scl in samples:
            plane.location = loc
            plane.rotation_euler = rot
            plane.scale = scl
            plane.keyframe_insert("location", frame=f)
            plane.keyframe_insert("rotation_euler", frame=f)
            plane.keyframe_insert("scale", frame=f)
        # The material holds the fade at the intensity, over the plane's authored
        # opacity, which the bake leaves as it was (Set Intensity retunes the hold).
        cls._hold_fade(plane)
        return plane

    #: The channels a bake keys (:meth:`_bake_plane`), what Unbake clears.
    _BAKE_PATHS = ("location", "rotation_euler", "scale")

    @classmethod
    def _clear_baked_keys(cls, plane):
        """Delete the bake's curves (:attr:`_BAKE_PATHS`) so the drivers can drive the
        channels again, and a version 2 bake's fade keys (:meth:`_follows_opacity`);
        every other curve is the artist's and stays -- an ``opacity`` or visibility
        they animated (mirror of mayatk's). An action left empty is dropped."""
        import bpy

        import blendertk as btk  # bound late: anim_utils ranks above rig_utils

        ad = plane.animation_data
        if ad is None or ad.action is None:
            return
        path = f'["{cls.OPACITY_ATTR}"]'
        v2 = cls._follows_opacity(plane)
        for data_path in cls._BAKE_PATHS + ((path,) if v2 else ()):
            cls._remove_fcurves(plane, data_path)
        if v2 and plane.get(cls.OPACITY_ATTR) is not None:
            plane[cls.OPACITY_ATTR] = 1.0  # its keys were a v2 bake's fade: authored again
        if not btk.AnimUtils.get_fcurves([plane]):
            action = ad.action
            ad.action = None
            if action.users == 0:
                bpy.data.actions.remove(action)

    @classmethod
    def unbake_planes(cls, planes=None):
        """Restore the live drivers on baked shadow planes — the reverse of
        :meth:`bake_planes`, so a rig exported earlier can be edited again. Works off the
        stamps; a plane that predates them is skipped with a warning.

        Returns:
            The list of planes whose drivers were restored.
        """
        restored = []
        for plane in cls.find_shadow_planes(planes):
            if cls.plane_is_live(plane):
                continue
            rig = cls.from_plane(plane)
            if (
                rig is None
                or rig.group is None
                or rig.contact is None
                or rig.material is None
            ):
                cls.logger.warning(
                    f"{plane.name}: built before the stamps or missing its rig objects; "
                    "re-create the rig to restore its drivers."
                )
                continue
            rig._separate()
            cls._clear_baked_keys(plane)
            rig.setup_drivers()
            restored.append(plane)
        if restored:
            cls.refresh_export_metadata()
        return restored

    # ------------------------------------------------------------------ delete
    def delete(self, delete_textures=False):
        """Delete this rig completely. See :meth:`delete_rigs`."""
        return self.delete_rigs([self.shadow_plane], delete_textures=delete_textures)

    @classmethod
    def delete_rigs(cls, planes=None, delete_textures=False):
        """Tear down shadow rig(s) completely — live or baked (mirror of
        mayatk's ``delete_rigs``).

        Removes, per plane: the plane and its enclosing ``*_shadow_grp``
        empty (when it holds nothing but the plane and its contact), the
        contact empty (via the ``shadowContact`` ID-pointer prop stamped at
        create, with a name-based fallback for rigs built before it), and the
        material + silhouette image datablocks once nothing else uses them --
        drivers die with their datablocks. The targets and the shared
        shadow-source empty are left untouched; the ``shadows`` channel is
        republished afterwards.

        Args:
            planes: Shadow plane object(s)/name(s); None deletes every
                shadow rig in the file.
            delete_textures: Also remove its silhouette and horizon map from
                disk, those this file wrote and no other plane reads; one
                another file wrote is left, named in a warning.

        Returns:
            The list of deleted planes' names.
        """
        import bpy

        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        planes = cls.find_shadow_planes(planes)
        deleted = []
        repack = False
        previous = cls._sampled_atlases()
        # The deleted rigs' own PNGs, asked while the planes tell whose they are.
        maps = cls._doomed_maps(planes)
        for p in planes:
            if cls._linked(p):
                # Linked/overridden datablocks can't be torn down from here —
                # delete the rig in its source file (mirror of mayatk's
                # referenced-plane skip).
                cls.logger.warning(f"Skipping linked shadow plane: {p.name}")
                continue
            # A live preview is display state, not rig content: stand it down
            # first, or the plane leaves the file hidden behind its overlay.
            if ShadowPreview.is_attached(p):
                ShadowPreview.detach(p)
            name = p.name
            mats = cls._worn(p)
            images = [node.image for node in cls._map_nodes(p) if node.image]
            # An atlased rig leaves its tile behind; the survivors repack below.
            atlased = bool(ptk.ShadowAtlas.sampled(cls._stamps(p)))
            group, contact = cls._own_support(p)
            # The contact of targets sharing no parent hangs in the group too.
            if group is not None and not (
                group.type == "EMPTY"
                and ptk.ShadowRecord.is_rig_group(group.name)
                and all(child in (p, contact) for child in group.children)
            ):
                group = None  # never a user's own parent

            mesh = p.data
            bpy.data.objects.remove(p, do_unlink=True)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
            if group is not None:
                bpy.data.objects.remove(group, do_unlink=True)
            try:
                if isinstance(contact, bpy.types.Object):
                    bpy.data.objects.remove(contact, do_unlink=True)
            except (ReferenceError, RuntimeError):
                pass  # already gone (dead pointer)
            for mat in mats:
                if mat.users == 0:
                    bpy.data.materials.remove(mat)
            # Each once: two materials can share an image, and the second
            # remove() would dereference a freed datablock (ReferenceError).
            for block in dict.fromkeys(images):
                if block.users == 0:
                    bpy.data.images.remove(block)
            deleted.append(name)
            repack = repack or atlased
        if delete_textures:
            cls.delete_orphaned_textures(maps)
        else:  # the datablocks no material holds: a horizon map's, a packed plane's own
            ShadowImages(cls).release(maps)
        if repack:
            cls._repack_atlased(previous)
        if deleted:
            cls.refresh_export_metadata()
        return deleted

    @classmethod
    def plane_materials(cls, planes=None):
        """The materials shadow *planes* wear (every plane when None), once each.

        What an exporter asks to shade unlit
        (``MaterialRecords._unlit_materials``). The Live Horizon Preview draws
        over a plane without touching its slots, so they ARE the real material
        (mayatk looks through its stand-in).
        """
        found = {}
        for plane in cls.find_shadow_planes(planes):
            for mat in cls._worn(plane):
                found.setdefault(mat.name, mat)
        return list(found.values())

    @classmethod
    def set_intensity(cls, planes, value):
        """Overall darkness of *planes*' shadows, 0-1: the ``shadowIntensity``
        dial (the record's ``intensity``). Mirror of mayatk's.

        A live rig's material driver multiplies it into the fade, and a baked
        one's hold reads it. A plane whose fade holds a value of its own -- its
        links broken on purpose, or a bake from before the fade moved onto the
        material -- already holds the old intensity, so that fade
        (:meth:`_fade_plug`) is rescaled by new / old (a v2 bake's fade keys
        keep their shape). Every reader caps the fade it evaluates by the
        published intensity.

        Parameters:
            planes: Shadow plane object(s)/name(s), or anything that resolves
                one (:meth:`find_shadow_planes`).
            value: The new intensity, clamped to 0-1.

        Returns:
            The planes changed.
        """
        value = min(1.0, max(0.0, float(value)))

        def rescale(plane, old, how, curves):
            if how == "keys":
                ratio = value / old if old > 1e-6 else None
                for fc in curves:
                    # Nothing left to scale from zero: the dial is the fade.
                    cls._remap_key_values(
                        fc, (lambda v: v * ratio) if ratio is not None else None, value
                    )
            elif how is None:
                owner, data_path = cls._fade_plug(plane)
                current = float(owner.path_resolve(data_path))
                cls._set_plug(
                    owner,
                    data_path,
                    min(1.0, current * value / old) if old > 1e-6 else value,
                )

        return cls._retune(
            planes,
            "shadowIntensity",
            value,
            cls._fade_plug,
            rescale,
            "Shadow Intensity",
        )

    @classmethod
    def set_ground_height(cls, planes, value):
        """World height of the floor under *planes*: the ``groundHeight`` stamp
        (the record's ``ground``) the live drivers lay the plane on, plus
        the lift (``ptk.ShadowRecord.GROUND_LIFT`` in the scene's units) --
        for a floor that is not at 0. Mirror of mayatk's (its ``translateY``
        is Blender's up channel, ``location[2]``).

        A plane the drivers no longer drive is laid on it too: a held
        ``location[2]`` is set to the floor plus the lift, as the live
        driver writes it (the stamp may be stale on a plane moved by hand);
        keyed ones shift by the difference (they were baked from the old
        stamp).

        Parameters:
            planes: Shadow plane object(s)/name(s), or anything that resolves
                one (:meth:`find_shadow_planes`).
            value: The floor's new height (world units, Blender's Z).

        Returns:
            The planes changed.
        """
        value = float(value)

        def move(plane, old, how, curves):
            if how == "keys":
                for fc in curves:
                    cls._remap_key_values(fc, lambda v: v + value - old)
            elif how is None:
                plane.location[2] = value + cls._ground_lift()

        return cls._retune(
            planes,
            "groundHeight",
            value,
            ("location", 2),
            move,
            "Shadow Ground Height",
        )

    @classmethod
    def _retune(cls, planes, stamp, value, channel, carry, label):
        """Set *stamp* to *value* on every shadow plane in *planes*, and hand
        what a live driver would have done with it to ``carry(plane, old, how,
        curves)`` -- *how* is ``"driven"`` (a driver owns *channel*, a
        ``(data_path, index)`` on the plane or a callable giving ``(owner,
        data_path)`` for a plane, and reads the stamp itself; it outranks any
        keys), ``"keys"`` (fcurves of the plane's action do: *curves*) or None
        (it holds a value of its own). One undo step; republishes the export
        record."""
        import blendertk as btk
        from blendertk.core_utils._core_utils import CoreUtils

        changed = []
        with CoreUtils.undo_chunk(label):
            for plane in cls.find_shadow_planes(planes):
                if plane.get(stamp) is None:
                    continue
                old = float(plane[stamp])
                cls.HOST.stamp(plane, {stamp: value})
                if callable(channel):
                    (owner, data_path), index = channel(plane), 0
                else:
                    owner, (data_path, index) = plane, channel
                ad = owner.animation_data
                curves = []
                if ad is not None and any(
                    d.data_path == data_path and d.array_index == index
                    for d in ad.drivers
                ):
                    how = "driven"
                else:
                    curves = [
                        fc
                        for fc in btk.AnimUtils.get_fcurves([plane])
                        if owner == plane
                        and fc.data_path == data_path
                        and fc.array_index == index
                    ]
                    how = "keys" if curves else None
                carry(plane, old, how, curves)
                plane.update_tag()
                changed.append(plane)
            if changed:
                cls.refresh_export_metadata()
        return changed

    @staticmethod
    def _remap_key_values(fc, fn, constant=None):
        """Map every key value of *fc* (and both its handles, so the curve's
        shape rides along) through *fn*; with *fn* None, set them all to
        *constant* (handles flat)."""
        n = len(fc.keyframe_points)
        if not n:
            return
        for prop in ("co", "handle_left", "handle_right"):
            values = [0.0] * (2 * n)
            fc.keyframe_points.foreach_get(prop, values)
            values[1::2] = [fn(v) if fn is not None else constant for v in values[1::2]]
            fc.keyframe_points.foreach_set(prop, values)
        fc.update()

    @classmethod
    def _rig_attr_names(cls):
        """Every custom property the rig stamps on a plane (or its group), by name."""
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        names = ptk.ShadowRecord.stamps() | {ShadowPreview.HIDDEN_PROP}
        for key, value in vars(cls).items():
            if key.endswith(("_ATTR", "_PROP")) and isinstance(value, str):
                names.add(value)
            elif key.endswith(("_ATTRS", "_PROPS")) and isinstance(value, tuple):
                names.update(v for v in value if isinstance(v, str))
        return names

    @staticmethod
    def _remove_fcurves(obj, data_path):
        """Delete the keyed curves on *data_path* from the action animating *obj*.

        Through the slot that animates it (``AnimUtils.get_fcurves``): another
        ID's curves in a shared action are never touched.
        """
        import blendertk as btk  # bound late: anim_utils ranks above rig_utils

        anim = btk.AnimUtils
        action, slot = anim._animating(getattr(obj, "animation_data", None))
        if action is None:
            return
        for fc in [f for f in anim.get_fcurves([obj]) if f.data_path == data_path]:
            anim._remove_fcurve(action, slot, fc)

    @classmethod
    def detach_planes(cls, planes=None, suffix="_plane"):
        """Turn shadow rig(s) into plain textured planes: no rig, nothing extra.

        For a shadow that stays where it is (a static prop's, its links broken
        on purpose): what exports is a quad, one unlit material and one PNG.
        Mirror of mayatk's. Per plane --

        * the silhouette is written to ``<silhouette><suffix>.png`` beside it
          with the plane's CURRENT fade multiplied into its alpha -- its live
          one (:meth:`viewport_fade`), the value the rig's material computed
          per frame, or for a baked plane (its fade held at its intensity) the
          fade every reader evaluates there (:meth:`plane_fade`);
        * the material becomes Blender's unlit model (:meth:`_assign_unlit_texture`:
          an Emission shader mixed with a Transparent BSDF by that PNG's
          alpha), which the GLB writes ``KHR_materials_unlit``
          (``MaterialRecords._unlit_materials``) and the FBX carries as a
          plain textured material;
        * the drivers, the contact empty and the old material go, and so does
          every custom property the rig stamped (on the plane, and the driven
          intermediates on its group) -- the plane is no longer a shadow
          plane, so no tool re-places, re-renders or exports it as one.

        The plane keeps its world transform where the rig left it, and its
        group (the parent its keys are in); any keys on its transform channels
        stay, and the opacity keys go with the fade. An atlased plane is
        unpacked first, so its UVs span its own PNG. One undo step; the
        ``shadows`` channel is republished after.

        Parameters:
            planes: Shadow plane object(s)/name(s), or anything that resolves
                one (:meth:`find_shadow_planes`); ``None`` detaches every rig.
            suffix: Appended to the silhouette's file stem for the new PNG.

        Returns:
            ``{plane name: png path}`` for each plane detached.
        """
        import bpy
        import numpy as np

        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        planes = [
            p
            for p in cls.find_shadow_planes(planes)
            if not cls._linked(p)
        ]
        done = {}
        if not planes or not cls._can_write("Not detached"):
            return done
        with CoreUtils.undo_chunk("Detach Shadow Planes"):
            atlased = [p for p in planes if cls.plane_is_atlased(p)]
            if atlased:
                cls.unpack_atlas(atlased)
            bpy.context.view_layer.update()
            depsgraph = CoreUtils._evaluated_depsgraph()
            for plane in planes:
                if ShadowPreview.is_attached(plane):
                    ShadowPreview.detach(plane)
                source = cls._plane_texture_path(plane)
                pixels = (
                    cls.HOST.read_png(source) if source and os.path.isfile(source) else None
                )
                if pixels is None:
                    cls.logger.warning(
                        f"Not detached: {plane.name} has no silhouette on disk "
                        f"({source or 'no image node'})."
                    )
                    continue
                fade = (
                    cls.viewport_fade(plane)
                    if cls.plane_is_live(plane)
                    else cls.plane_fade(plane)
                )
                world = plane.evaluated_get(depsgraph).matrix_world.copy()
                rgba = np.array(pixels, dtype=np.float32)
                rgba[..., 3] = np.rint(rgba[..., 3] * max(0.0, min(1.0, fade)))
                try:
                    path, image = cls._save_detached(source, suffix, rgba.astype(np.uint8))
                except (OSError, ValueError) as error:
                    cls.logger.warning(f"Not detached: {plane.name}: {error}")
                    continue
                if cls.HOST.borrows(plane):
                    cls.HOST.give_own(plane)

                cls._strip_drivers(plane)
                cls._remove_fcurves(plane, f'["{cls.OPACITY_ATTR}"]')
                group, contact = cls._own_support(plane)
                old = cls._worn(plane)
                shown = [node.image for node in cls._map_nodes(plane) if node.image]
                names = cls._rig_attr_names()
                for name in names:
                    if name in plane:
                        del plane[name]
                if group is not None and ptk.ShadowRecord.is_rig_group(group.name):
                    for name in names:
                        if name in group:
                            del group[name]
                try:
                    if isinstance(contact, bpy.types.Object) and contact != plane:
                        bpy.data.objects.remove(contact, do_unlink=True)
                except (ReferenceError, RuntimeError):
                    pass  # already gone (dead pointer)
                cls._assign_unlit_texture(plane, image)
                for mat in old:
                    if mat.users == 0:
                        bpy.data.materials.remove(mat)
                for img in dict.fromkeys(shown):
                    if img != image and img.users == 0:
                        bpy.data.images.remove(img)
                # The drivers placed it; nothing does now. Where it stood.
                plane.matrix_world = world
                done[plane.name] = path
            if done:
                cls.refresh_export_metadata(list(done))
        if done:
            cls.logger.info(
                f"Detached {len(done)} shadow plane(s) to textured planes: "
                + ", ".join(done)
            )
        return done

    @classmethod
    def _assign_unlit_texture(cls, plane, image):
        """Give *plane* a fresh unlit material showing *image* (colour + alpha).

        Blender's unlit model on the ACTIVE output -- an Emission shader
        (strength 1, the texture's colour) mixed with a Transparent BSDF by the
        texture's alpha: what Blender renders and
        ``MaterialRecords._unlit_materials`` reads unlit. Beside it, the
        exporters' inactive output (:meth:`_add_export_output`): without it
        the FBX carried a bare material and the PNG never reached the GLB.
        """
        import bpy

        from blendertk.mat_utils._mat_utils import MatUtils

        name = f"{plane.name}_mat"
        mat = bpy.data.materials.new(name)
        nt = MatUtils.get_node_tree(mat, create=True)
        nt.nodes.clear()
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.name = "plane_tex"
        tex.image = image
        emis = nt.nodes.new("ShaderNodeEmission")
        emis.inputs["Strength"].default_value = 1.0
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(tex.outputs["Color"], emis.inputs["Color"])
        nt.links.new(tex.outputs["Alpha"], mix.inputs["Fac"])
        nt.links.new(transp.outputs[0], mix.inputs[1])
        nt.links.new(emis.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs["Surface"])
        cls._add_export_output(nt, tex, out)
        cls._overlay_display(mat)
        plane.data.materials.clear()
        plane.data.materials.append(mat)
        return mat

    # ------------------------------------------------------------------ the plane's network
    @staticmethod
    def _linked(block):
        """Whether another file holds the datablock *block*."""
        return bool(block.library or block.override_library)

    @classmethod
    def _shared(cls, plane, block):
        """Whether *block*, a mesh, material or image *plane* draws with, is
        another file's, or a mesh or material that draws another object too."""
        import bpy

        if cls._linked(block):
            return True
        if isinstance(block, bpy.types.Image) or block.users - block.use_fake_user < 2:
            # A material on a shared mesh has the one user: the mesh is shared.
            return False
        return any(o != plane and block in (o.data, *cls._worn(o)) for o in bpy.data.objects)

    @staticmethod
    def _image_feeding(node):
        """The nearest image node upstream of *node*, or None."""
        queue, seen = [node], set()
        while queue:
            at = queue.pop(0)
            if at.type == "TEX_IMAGE":
                return at
            if at not in seen:
                seen.add(at)
                queue += [link.from_node for i in at.inputs for link in i.links]
        return None

    @classmethod
    def _map_nodes(cls, plane):
        """The image node each material of *plane* draws its shadow with: the
        one that feeds the output that renders, else another output (the
        exporters': :meth:`_add_export_output`), else the one the rig calls
        ``shadow_tex``. Never by that name first: a material that came home from
        Maya holds its nodes under their names there."""
        found = []
        for tree in (m.node_tree for m in cls._worn(plane) if m.node_tree):
            outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
            outputs.sort(key=lambda n: not n.is_active_output)
            fed = filter(None, map(cls._image_feeding, outputs))
            found.append(next(fed, None) or tree.nodes.get("shadow_tex"))
        return [node for node in found if node is not None]

    @classmethod
    def _plane_texture_image(cls, plane):
        """The plane material's silhouette image datablock (SSoT; survives retexturing)."""
        return next((node.image for node in cls._map_nodes(plane) if node.image), None)

    @classmethod
    def _give_own(cls, plane):
        """A mesh and materials of its own for a *plane* that shares them
        (:meth:`BlenderShadowRigHost.borrows`), their fade driven by its own
        stamps; held at its intensity when the drivers' objects are gone. A
        library override keeps the library's mesh and wears them in its slots."""
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        if ShadowPreview.is_attached(plane):
            ShadowPreview.detach(plane)
        if not plane.override_library and cls._shared(plane, plane.data):
            plane.data = plane.data.copy()
        lost = False
        for slot in plane.material_slots:
            theirs = slot.material
            if theirs is None or not cls._shared(plane, theirs):
                continue
            mat = theirs.copy()
            if plane.override_library:
                slot.link = "OBJECT"
            slot.material = mat
            mat.name = f"{plane.name.removesuffix('_shadow')}_shadow_mat"
            ad = mat.node_tree.animation_data if mat.node_tree else None
            variables = [v for d in (ad.drivers if ad else ()) for v in d.driver.variables]
            for target in (t for variable in variables for t in variable.targets):
                lost = lost or target.id is None
                if target.id is not None and target.id.get("basePlaneSize") is not None:
                    target.id = plane
            if variables:
                RigUtils.refresh_drivers([mat.node_tree])
        if lost:
            cls._hold_fade(plane)

    @staticmethod
    def _overriding(plane):
        """``{an object of its library: the override that stands for it here}`` for
        a *plane* that is a library override: its pointers may name the library's."""
        import bpy

        if not plane.override_library:
            return {}
        return {o.override_library.reference: o for o in bpy.data.objects if o.override_library}

    @classmethod
    def _plane_contact(cls, plane):
        """The plane's contact empty (the ID-pointer stamp, else the naming convention:
        ``<base>_contact_loc``, or ``<base>_contact`` in a file saved before the
        name mirrored mayatk's)."""
        import bpy

        contact = plane.get(cls._CONTACT_PROP)
        try:
            if isinstance(contact, bpy.types.Object):
                contact.name  # a dead pointer raises here
                return cls._overriding(plane).get(contact, contact)
        except ReferenceError:
            pass
        if plane.name.endswith("_shadow"):
            base = plane.name[: -len("_shadow")]
            for suffix in (cls._CONTACT_SUFFIX, "_contact"):
                found = bpy.data.objects.get(f"{base}{suffix}")
                if found is not None:
                    return found
        return None

    @classmethod
    def _own_support(cls, plane):
        """``(group, contact)`` that *plane* alone is driven through. None for
        one another file holds or another plane is driven through too: a copy
        hangs on those of the rig it was made from, which keeps them."""
        others = [other for other in cls.find_shadow_planes() if other != plane]
        group, contact = plane.parent, cls._plane_contact(plane)
        if group is not None and (
            cls._linked(group) or any(other.parent == group for other in others)
        ):
            group = None
        if contact is not None and (
            cls._linked(contact) or any(cls._plane_contact(other) == contact for other in others)
        ):
            contact = None
        return group, contact

    def _stamp_rig_links(self):
        """Link the plane to its targets, source and contact (ID-pointer props, rename-proof;
        the targets a group of them, each under its place: the form a node's link takes,
        ``NodeUtils.linked``, so they cross a transfer as the links Maya's twin holds) — the
        handles the re-attach paths need after the Python instance is gone. The targets' names
        stand beside their links: a release before 0.34 reads nothing else."""
        p = self.shadow_plane
        p[self._TARGETS_PROP] = json.dumps([target.name for target in self.targets])
        p[self._LINKS_PROP] = {str(place): target for place, target in enumerate(self.targets)}
        p[self._SOURCE_PROP] = self.light
        if self.contact is not None:
            p[self._CONTACT_PROP] = self.contact

    @classmethod
    def _rig_links(cls, plane):
        """``(targets, source)`` the plane was built from; ``([], None)`` for rigs built
        before the stamps. The link to a target keeps it in the file once it is
        deleted, in no scene: it casts nothing there, and is no target (unless the
        plane is in none either, as in a library)."""
        import bpy
        from blendertk.node_utils._node_utils import NodeUtils

        def in_a_scene(obj):
            return bpy.context.scene.objects.get(obj.name) == obj or bool(obj.users_scene)

        held = plane.get(cls._LINKS_PROP)
        if held is None:
            held = plane.get(cls._TARGETS_PROP)
        if isinstance(held, str):  # a rig stamped with its targets' names alone
            try:
                names = json.loads(held or "[]")
            except (TypeError, ValueError):
                names = []
            found = [bpy.data.objects.get(str(name)) for name in names]
        else:
            _many, places = NodeUtils.linked(held) or (True, {})
            found = list(places.values())  # in the order of their places
        here = cls._overriding(plane)
        targets = [here.get(o, o) for o in found if isinstance(o, bpy.types.Object)]
        if not all(map(in_a_scene, targets)) and in_a_scene(plane):
            targets = [o for o in targets if in_a_scene(o)]
        source = plane.get(cls._SOURCE_PROP)
        try:
            if not isinstance(source, bpy.types.Object):
                source = None
            else:
                source.name
        except ReferenceError:
            source = None
        return targets, here.get(source, source)

    @classmethod
    def _unlinked_reason(cls, plane):
        """Why :meth:`from_plane` finds no rig for *plane*: it was built before
        the links were stamped, or what they link is gone."""
        if all(plane.get(prop) is None for prop in (cls._LINKS_PROP, cls._TARGETS_PROP)):
            return "it was built before the target/source stamps"
        targets, _source = cls._rig_links(plane)
        return "its targets are gone" if not targets else "its source is gone"

    @classmethod
    def from_plane(cls, plane):
        """A rig instance re-attached to an existing *plane* via its stamps, or None when the
        plane predates them. Resolves what the Utility actions need: targets, source, contact,
        group, material, image, texture path, and the measured constants / canvas fractions."""
        targets, source = cls._rig_links(plane)
        if not targets or source is None:
            return None
        rig = cls(targets, name_base=plane.name.removesuffix("_shadow"))
        rig.shadow_plane = plane
        rig.light = source
        rig.image = cls._plane_texture_image(plane)
        rig.texture_path = cls._plane_texture_path(plane)
        for prop, field in (
            ("groundHeight", "ground_height"),
            ("objectHeight", "object_height"),
            ("footprintRadius", "footprint_radius"),
            ("basePlaneSize", "plane_size"),
        ):
            if plane.get(prop) is not None:
                setattr(rig, field, float(plane[prop]))
        if not rig.footprint_radius:
            rig._measure_targets()  # a plane stamped before the model props
        if all(plane.get(k) is not None for k in cls._CANVAS_PROPS):
            rig.canvas = tuple(float(plane[k]) for k in cls._CANVAS_PROPS)
        rig.contact = cls._plane_contact(plane)
        group = plane.parent
        if group is not None and ptk.ShadowRecord.is_rig_group(group.name):
            rig.group = group
        rig.rig_type = cls.plane_type(plane)
        rig.horizon_path = cls._plane_horizon_path(plane)
        return rig

    def set_source(self, source_name, position=None, size=None):
        """Re-point this rig at another source — an existing object or light, or an empty to
        create at *position* — and re-render its silhouette from there. A baked plane has its
        drivers restored first (its keys described the old source).

        Returns:
            The source object now linked.
        """
        self.light = self.ensure_source(source_name, position, targets=self.targets)
        if self.shadow_plane is not None and self.plane_is_baked(self.shadow_plane):
            self._clear_baked_keys(self.shadow_plane)
        if self.shadow_plane is not None:
            self._separate()
        self._stamp_rig_links()
        self.setup_drivers()
        self.refresh_silhouette([self.shadow_plane], size=size, refit=True)
        self._watch_nodes([self.light])
        return self.light

    @classmethod
    def rebuild(cls, plane, texture_res=None, recursive=None):
        """Tear a rig down and build it again from its own stamps — the same targets, source
        and ground — with the targets' CURRENT geometry and, optionally, a new resolution /
        descendant rule. The name base is kept, so the engine join key survives.

        Returns:
            The new :class:`ShadowRig`, or None when *plane* predates the stamps or its
            targets / source are gone.
        """
        return cls._rebuild(plane, texture_res, recursive)

    # ------------------------------------------------------------- follow source
    @classmethod
    def auto_recalculate(cls, on=True):
        """Follow Source: re-render a silhouette as soon as its source -- or its target
        -- has moved past :attr:`AUTO_RECALCULATE_DEG` / :attr:`AUTO_RECALCULATE_DISTANCE`
        (the panel's Follow Source box; mirror of mayatk's).

        The drivers already re-place the plane live; what goes stale is the drawn shape,
        one direction's projection of the target, so either end moving counts. A
        ``DepsgraphUpdated`` subscription compares every watched node's world matrix
        with the one last seen and queues ONE timer pass, which Recalculates the stale
        planes -- so a dragged light or prop re-projects as the drag settles (never
        during playback or a scrub: the first update after it re-projects the pose it
        stopped at). File-load aware; :meth:`create` and :meth:`set_source` watch their
        nodes. Off unsubscribes everything.
        """
        from blendertk.core_utils.script_job_manager import ScriptJobManager

        mgr = ScriptJobManager.instance()
        mgr.unsubscribe_all(cls._AUTO_OWNER)
        cls._auto_watched = {}
        cls._auto_on = bool(on)
        if not cls._auto_on:
            return
        mgr.subscribe("SceneOpened", cls._rearm_auto_recalculate, owner=cls._AUTO_OWNER)
        mgr.subscribe("DepsgraphUpdated", cls._on_depsgraph, owner=cls._AUTO_OWNER)
        cls._rearm_auto_recalculate()

    @classmethod
    def _rearm_auto_recalculate(cls):
        """Watch the source and the targets of every rig in the file (a file just
        loaded brings its own)."""
        cls._auto_watched = {}
        if not cls._auto_on:
            return
        for plane in cls.find_shadow_planes():
            targets, source = cls._rig_links(plane)
            cls._watch_nodes([source, *targets])

    @classmethod
    def _watch_nodes(cls, nodes):
        """Remember each of *nodes*' world matrix (a rig's source and its targets:
        either end of the projection moving goes stale; parents included, since
        ``matrix_world`` is the world one) so the next depsgraph update can tell
        whether it moved."""
        if not cls._auto_on:
            return
        for node in nodes:
            if node is not None:
                cls._auto_watched[node.name] = tuple(
                    tuple(row) for row in node.matrix_world
                )

    @staticmethod
    def _animating():
        """Is the timeline playing or being scrubbed? An animated node moves every
        frame; re-projecting per frame would drag playback down, and the first
        update after it stops re-projects the pose it stopped at."""
        import bpy

        screen = getattr(bpy.context, "screen", None)
        return bool(
            screen is not None
            and (
                getattr(screen, "is_animation_playing", False)
                or getattr(screen, "is_scrubbing", False)
            )
        )

    @classmethod
    def _on_depsgraph(cls):
        """The event: a watched node (a source or a target) whose world matrix changed
        queues one timer pass (the pass decides whether anything moved far enough)."""
        import bpy

        if not cls._auto_on or cls._auto_pending or cls._animating():
            return
        moved = False
        for name, last in list(cls._auto_watched.items()):
            obj = bpy.data.objects.get(name)
            if obj is None:
                cls._auto_watched.pop(name, None)
                continue
            now = tuple(tuple(row) for row in obj.matrix_world)
            if now != last:
                cls._auto_watched[name] = now
                moved = True
        if not moved:
            return
        cls._auto_pending = True
        try:
            bpy.app.timers.register(cls._auto_fire, first_interval=0.0)
        except Exception:  # no timers here (a headless run drives the pass itself)
            cls._auto_pending = False

    @classmethod
    def recalculate_stale(cls, planes=None):
        """Recalculate the silhouettes (of *planes*, default all) whose source moved past
        the Follow Source thresholds; the rest are left alone. Returns the planes re-rendered."""
        stale = cls._stale_planes(planes)
        if not stale:
            return []
        done = cls.refresh_silhouette(stale)
        # the re-render moved nothing, but the rigs' nodes are re-read
        for plane in done:
            targets, source = cls._rig_links(plane)
            cls._watch_nodes([source, *targets])
        return done

    # ------------------------------------------------------------------ record
    @staticmethod
    def unit_scale():
        """Meters per Blender unit now: what turns the stamps, which are
        Blender units, into the record's meters (:meth:`plane_record`) where
        no write states its own unit (``ctx.unit``). ``btk.Units.metres_per``
        -- the scene's ``scale_length``, 1 under a unit system of None, as
        the FBX writer reads it."""
        from blendertk.core_utils.units import Units

        return Units.metres_per("internal")

    @classmethod
    def _ground_lift(cls):
        """How far over its ground the quad sits, in Blender units: the
        record's ``ptk.ShadowRecord.GROUND_LIFT`` (meters), which every
        reader lifts by, in the scene's unit (read when the rig is built or
        laid on a ground)."""
        return ptk.ShadowRecord.GROUND_LIFT / cls.unit_scale()

    @classmethod
    def plane_record(cls, plane, unit_scale=None):
        """One plane's ``shadows`` v5 record (the engine contract in
        ``pythontk/docs/reference/formats/shadow_planes.md``): its name, the source and
        contact objects the engine reads at runtime, the projection model's
        inputs and the canvas it places, the fade's terms (the source's ramp
        ``ptk.ShadowRecord.SOURCE_RAMP``, which the preview ramps over too),
        the horizon map, and the silhouette (its image, atlas tile and whether
        a reader draws it: the rig's type) -- every length in meters, the
        stamps' Blender units times *unit_scale*. Works off the stamps, so it
        needs no Python instance and survives a rig built in an earlier
        session.  One entry of the scene record :meth:`export_record`
        produces; a plane not yet baked has no ``horizon``, which
        :meth:`export_record` bakes first.

        Parameters:
            plane: The shadow plane.
            unit_scale: Meters per Blender unit in the file the record rides
                (``ctx.unit``); ``None`` reads the scene's (:meth:`unit_scale`).
        """
        from blendertk.node_utils.data_nodes import DataNodes

        unit = cls.unit_scale() if unit_scale is None else float(unit_scale)
        _, source = cls._rig_links(plane)
        contact = cls._plane_contact(plane)
        return ptk.ShadowRecord.plane(
            cls._stamps(plane),
            name=plane.name,
            source=source.name if source is not None else "",
            contact=contact.name if contact is not None else "",
            directional=source is not None and cls.source_is_directional(source),
            texture=cls._plane_texture_path(plane),
            unit_scale=unit,
            horizon=cls._horizon_params(plane, unit),
            paths=DataNodes.record_paths(name=plane, source=source, contact=contact),
        )

    @classmethod
    def plane_fade(cls, plane):
        """The fade *plane* draws at the current frame, as every reader
        evaluates it (``ptk.ShadowRecord.fade`` over :meth:`plane_record`,
        Z-up): its source and contact where they stand now; its intensity
        when either is gone (mirror of mayatk's)."""
        _, source = cls._rig_links(plane)
        contact = cls._plane_contact(plane)
        record = cls.plane_record(plane)
        if source is None or contact is None:
            return ptk.ShadowRecord.fade(record, cls.unit_scale())
        light = direction = None
        world = source.matrix_world
        if record["source_type"] == "directional":
            direction = tuple(-world.col[2].xyz)  # a sun's -Z
        else:
            light = tuple(world.translation)
        where = tuple(contact.matrix_world.translation)
        return ptk.ShadowRecord.fade(
            record, cls.unit_scale(), where, light, direction=direction, up=2
        )

    # ------------------------------------------------------------- horizon map
    def _contact_frame(self):
        """The contact empty's world matrix — the horizon map's frame: origin
        at the contact, axes the target's own."""
        import numpy as np

        node = self.contact if self.contact is not None else self.targets[0]
        return np.array(node.matrix_world, dtype=float)

    def _horizon_space(self):
        """What the horizon map is baked in, in Blender units."""
        frame, contact = self._contact_frame().T, self._contact_point()
        return {"frame": frame, "contact": contact, "ground": self.ground_height, "up": 2}

    @classmethod
    def _horizon_params(cls, plane, unit=1.0):
        """The record's ``horizon`` block from the stamps, whatever the rig's
        type; ``{}`` for a rig not baked yet. Its lengths (``bounds``,
        ``height_scale``) are the stamps' Blender units times *unit*: meters
        per Blender unit for the record, 1 for the rig's own reads."""
        return ptk.ShadowRecord.horizon(cls._stamps(plane), unit, cls.HORIZON_FRAME)

    # ------------------------------------------------------------------ orchestration
    @classmethod
    def create(
        cls,
        targets,
        light_pos=None,
        texture_res=512,
        *,
        source_name=ShadowRigBase.DEFAULT_SOURCE_NAME,
        recursive=True,
        mode="orbit",
        ground_height=0.0,
        rig_type="projected",
        horizon_size=None,
        horizon_spans=None,
        name_base=None,
    ):
        """Build a projected-shadow rig for ``targets`` (mirror of mayatk's ``ShadowRig.create``).

        ``source_name`` is any existing object's name (a light included; a ``SUN`` projects
        along its direction) or the name of an Empty to create at ``light_pos``; one plane is
        built per source, so call :meth:`create_for_sources` for several. The silhouette is
        always the projection through the source. ``mode`` has one value,
        ``"orbit"``; any other builds as orbit.

        ``rig_type`` is ``"projected"`` (default: a reader draws the silhouette) or
        ``"horizon"`` (it marches the horizon map, the silhouette its fallback and the DCC
        preview). Either bakes the targets' horizon map (:meth:`bake_horizon`), which every
        plane carries so the engine can follow a runtime light. ``horizon_size`` /
        ``horizon_spans`` are that map's footprint pixels per side and solid spans per column
        (``pythontk.ShadowHorizon``'s measured defaults when None). ``name_base`` is what the
        rig's objects and images are named after; None: its target and its source, under names
        that are free.

        Note: a failed build rolls itself back — every datablock created up to
        the failure (including a source empty this call created) and any
        half-written texture are removed before the exception re-raises
        (mirror of mayatk's node-diff rollback).
        """
        import bpy

        if rig_type not in cls.RIG_TYPES:
            raise ValueError(f"rig_type {rig_type!r} is not one of {cls.RIG_TYPES}.")
        rig = cls(
            targets=targets,
            ground_height=ground_height,
            mode=mode,
            source_name=source_name,
            name_base=name_base,
        )
        if not rig.targets:
            raise ValueError("Shadow Rig needs at least one target object.")
        rig.rig_type = rig_type
        pre = {
            coll: {d.name for d in getattr(bpy.data, coll)}
            for coll in ("objects", "meshes", "materials", "images")
        }
        try:
            rig.get_or_create_shadow_source(position=light_pos, source_name=source_name)
            rig.create_contact_locator()
            rig.create_shadow_plane()
            rig.create_silhouette_texture(texture_res, recursive=recursive)
            rig.create_material()
            # The group BEFORE the drivers: it carries the model's level-1
            # intermediates the plane's channels read.
            rig.group = RigUtils.create_group(
                f"{rig._name_base}_shadow_grp", children=[rig.shadow_plane]
            )
            # Targets sharing no parent: the contact hangs in the rig's own
            # group (at the world origin), so it ships with the plane.
            if rig.contact.parent is None:
                RigUtils.parent_keep_transform(rig.contact, rig.group)
            rig._stamp_rig_links()
            rig.setup_drivers()
            # Follow Source, when it is on: either end of the projection.
            rig._watch_nodes([rig.light, *rig.targets])
            # Every rig carries its horizon map (shadows v3). A Horizon rig
            # draws it, so its failed bake fails the build; a Projected one
            # draws its silhouette and is built without it, warned
            # (mirror of mayatk's: an export bakes it, or names the plane it
            # leaves out).
            try:
                rig.bake_horizon(size=horizon_size, spans=horizon_spans)
            except (ValueError, RuntimeError, OSError) as error:
                if rig_type == "horizon":
                    raise
                rig.logger.warning(
                    f"{rig.shadow_plane.name}: no horizon map baked ({error}); an "
                    "export bakes one, or leaves the plane out of the shadows record."
                )
        except Exception:
            # Roll back the partial build — a failed create() must not leave
            # orphan datablocks (or a half-written texture) behind. Objects
            # first, so dependent datablocks drop to zero users; a datablock
            # a reused-name path merely mutated is pre-existing and stays.
            for coll in ("objects", "meshes", "materials", "images"):
                data = getattr(bpy.data, coll)
                for d in [d for d in data if d.name not in pre[coll]]:
                    try:
                        data.remove(d)
                    except (ReferenceError, RuntimeError):
                        pass  # already cascaded away
            cls.delete_orphaned_textures((rig.texture_path, rig.horizon_path))
            raise

        # Publish the engine hand-off record onto the data_export carrier
        # (authoring-time publish; the Scene Exporter re-refreshes at export).
        cls.refresh_export_metadata()
        movers = rig._independent_movers() if len(rig.targets) > 1 else []
        if movers:
            rig.logger.warning(
                f"{', '.join(m.name for m in movers)} move on their own (keyed): a "
                "Combined shadow is one rigid caster -- its map and anchor follow the "
                "contact -- so at runtime their shadows stay where they were drawn. "
                "Use Planes: Per object for props that move independently."
            )
        rig.logger.success(
            f"Shadow rig '{rig._name_base}' ({rig.mode}) — plane {rig.shadow_plane.name}, "
            f"source {rig.light.name}, texture {rig.texture_path}"
        )
        return rig
