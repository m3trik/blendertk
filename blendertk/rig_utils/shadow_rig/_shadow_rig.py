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

**Re-attaching.** The plane links its targets (a JSON name list), source and contact (ID
pointers), and stamps its measurements and canvas, so :meth:`ShadowRig.for_node` /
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

import json
import math
import os

import pythontk as ptk

from blendertk.rig_utils._rig_utils import RigUtils


class ShadowRig(ptk.LoggingMixin):
    """Projected-shadow rig for engine export (mirror of mayatk's ``ShadowRig``)."""

    MODES = ("orbit",)
    DEFAULT_SOURCE_NAME = "shadow_source"
    #: Where a new source stands when there is nothing to measure (:meth:`source_position`).
    DEFAULT_SOURCE_POSITION = (5.0, 5.0, 10.0)
    # The plane's fade channel — Maya's RenderOpacity attr of the same name.
    OPACITY_ATTR = "opacity"
    # Rename-proof handles the re-attach paths need once the instance is gone.
    _TARGETS_PROP = "shadowRigTargets"  # JSON list of target object names
    _SOURCE_PROP = "shadowRigSource"  # ID pointer to the source object
    _CONTACT_PROP = "shadowContact"  # ID pointer to the contact empty
    # The contact's name after its base, mayatk's (a saved name: the record states it).
    _CONTACT_SUFFIX = "_contact_loc"
    # The unit 3D direction (source -> contact; a sun's own direction) the
    # silhouette was rasterized from.
    _BEARING_PROPS = ("silhouetteBearingX", "silhouetteBearingY", "silhouetteBearingZ")
    # The canvas the PNG covers, as fractions of the projection model.
    _CANVAS_PROPS = ("canvasU0", "canvasU1", "canvasW0", "canvasW1")
    _RECURSIVE_PROP = "silhouetteRecursive"
    _STALE_BEARING_DEG = 10.0
    # The stale test's second yardstick: how far the source sat from the
    # contact when the silhouette was drawn (0 for a directional source). A
    # positional source moved in or out along the same bearing changes the
    # drawn shape too (perspective growth), and the bearing alone misses it.
    _DISTANCE_PROP = "silhouetteDistance"
    # The third: each target's world matrix in the contact's frame when the
    # silhouette was drawn (a digest; mirror of mayatk's ``_LAYOUT_ATTR``). A
    # Combined rig is one rigid caster -- one map, one anchor -- so a member
    # moved on its own changes what it draws while the source's bearing in
    # the contact's frame does not move at all.
    _LAYOUT_PROP = "silhouetteLayout"
    #: Follow Source (:meth:`auto_recalculate`) re-renders a silhouette once
    #: its source has moved this far: degrees of bearing, or this fraction of
    #: its distance (mirror of mayatk's).
    AUTO_RECALCULATE_DEG = 2.0
    AUTO_RECALCULATE_DISTANCE = 0.1
    #: Softness, a custom prop on a SOURCE object (the panel's Softness
    #: control): the diameter the shadow gives the source, in world units --
    #: for a sun its angular diameter in DEGREES -- overriding the light's
    #: own physical size (:meth:`source_size`). Absent = physical.
    SOFTNESS_ATTR = "shadowSoftness"
    # Follow Source's state: the event owner, the watched sources' last
    # world matrices (name -> tuple), and whether a timer pass is queued.
    _AUTO_OWNER = "ShadowRig.auto_recalculate"
    _auto_on = False
    _auto_pending = False
    _auto_watched: dict = {}
    _MATERIAL_OPACITY_PATH = 'nodes["opacity"].outputs[0].default_value'
    #: Rig types, in the order the panel lists them -- the record's
    #: (``ptk.ShadowRecord.RIG_TYPES``). ``projected`` draws one
    #: silhouette the drivers re-place; ``horizon`` adds a height-field map
    #: (``pythontk.ShadowHorizon``) the engine marches per frame so the
    #: outline follows a runtime light — see
    #: ``pythontk/docs/reference/formats/shadow_planes.md``.
    RIG_TYPES = ptk.ShadowRecord.RIG_TYPES
    _TYPE_PROP = "shadowRigType"
    #: The engine places the quad from the source object at runtime while this
    #: is on; off leaves the imported keys alone.
    FOLLOW_ATTR = "followSource"
    #: Silhouette atlas stamps: the atlas PNG's basename and the plane's inset
    #: rect in it (``scaleX, scaleY, offsetX, offsetY``, bottom-left origin).
    _ATLAS_TEX_PROP = "atlasTexture"
    _ATLAS_RECT_PROPS = ("atlasScaleX", "atlasScaleY", "atlasOffsetX", "atlasOffsetY")
    #: Horizon map stamps (the record's ``horizon`` block).
    _HORIZON_TEX_PROP = "horizonTexture"
    _HORIZON_INT_PROPS = ("horizonSize", "horizonSpans", "horizonLevels")
    # The footprint the map covers, in the contact's frame, and the height a
    # 16-bit channel value of 65535 stands for: the map's own scale, apart
    # from the plane's live ``maxStretch`` (a placement cap the user can
    # retune afterwards without a re-bake).
    _HORIZON_FLOAT_PROPS = (
        "horizonBoundsA0",
        "horizonBoundsA1",
        "horizonBoundsB0",
        "horizonBoundsB1",
        "horizonHeightScale",
    )
    _HORIZON_RECT_PROPS = (
        "horizonScaleX",
        "horizonScaleY",
        "horizonOffsetX",
        "horizonOffsetY",
    )
    _HORIZON_HASH_PROP = "horizonHash"
    #: The atlas the horizon block was packed into (the record's
    #: ``horizon.texture`` while packed) and the per-plane silhouette PNG a
    #: packed plane's image node no longer names.
    _HORIZON_ATLAS_PROP = "horizonAtlas"
    _SILHOUETTE_PROP = "silhouetteTexture"
    #: Each packed tile's pixel rect (row0, row1, col0, col1): Recalculate
    #: rewrites the texels in place without a repack.
    _ATLAS_PIXEL_PROPS = ("atlasRow0", "atlasRow1", "atlasCol0", "atlasCol1")
    _HORIZON_PIXEL_PROPS = ("horizonRow0", "horizonRow1", "horizonCol0", "horizonCol1")
    #: The map's bearing frame in FBX / glTF axes (right-handed Y-up), the
    #: contract's ``frame_a`` / ``frame_b``: the contact's local +X and the
    #: axis bearings increase toward. **The one place the twins differ by
    #: axis.** The frame is the contact's own local frame, so both DCCs mean
    #: "local +X, then the horizontal axis 90 deg from it" — but the vectors
    #: are written in the EXPORTER's axes: Maya's local +Z exports as FBX +Z,
    #: while Blender's exporter maps local +Y to FBX -Z, so the same rotation
    #: is ``(0, 0, -1)`` here (``pythontk/docs/reference/formats/shadow_planes.md``).
    HORIZON_FRAME = ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0))
    #: The ``shadows`` schema this producer writes -- stamped by the
    #: ``ptk.SceneRecords.SHADOWS`` declaration, never spelled here.
    METADATA_VERSION = ptk.SceneRecords.SHADOWS.version
    #: Atlas PNG per rig type, beside the silhouettes in the output dir.
    ATLAS_BASENAMES = {
        "projected": "shadow_atlas_projected.png",
        "horizon": "shadow_atlas_horizon.png",
    }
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
        self.material = None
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
            self._base = str(name_base)
            return

        # Naming base — first target, or "combined" for a multi-target shadow —
        # uniquified against existing rigs (Maya parity): every rig object,
        # material, image, and texture file is named off this base, and a
        # collision (two multi-target "combined" rigs, or re-creating a
        # target's rig) would hijack the older rig's material — create_material
        # rebuilds the reused node tree, killing that rig's opacity driver —
        # and overwrite its silhouette PNG.
        import bpy

        base = self.targets[0].name if len(self.targets) == 1 else "combined"
        # One plane per source: a non-default source joins the base so two
        # sources on one target get distinct objects and PNGs, while the
        # default keeps every existing name (Box_shadow, Box_shadow.png).
        if source_name and str(source_name) != self.DEFAULT_SOURCE_NAME:
            base = f"{base}_{source_name}"
        i, unique = 0, base
        while bpy.data.objects.get(f"{unique}_shadow_grp") is not None:
            i += 1
            unique = f"{base}{i}"
        self._base = unique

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
        lo, hi = self._world_bounds()
        loc = (
            (lo[0] + hi[0]) * 0.5,
            (lo[1] + hi[1]) * 0.5,
            lo[2],
        )  # center XY, min Z (ground-up)
        self.contact = RigUtils.create_locator(
            f"{self._base}{self._CONTACT_SUFFIX}",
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
    def ensure_source(cls, source_name=DEFAULT_SOURCE_NAME, position=None, targets=None):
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
        self, position=None, source_name=DEFAULT_SOURCE_NAME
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

    @classmethod
    def delete_orphaned_textures(cls, paths):
        """Delete each of *paths* -- a shadow plane's own silhouette or horizon
        PNG -- that no shadow plane in the file uses any more: what a discarded
        preview pass, or one a later pass renamed, leaves on disk. A path a
        plane still uses and a missing one are left, and so is a locked one,
        named in a warning (mirror of mayatk's). Paths compare as the
        filesystem names them (``ptk.FileUtils.remove_files``' *keep*):
        ``bpy.path.abspath`` and a plain join can differ in slash style or case
        on Windows, and a miss would delete a live texture.

        Returns:
            list: The paths removed.
        """
        live = [
            t
            for plane in cls.find_shadow_planes()
            for t in (cls._plane_texture_path(plane), cls._plane_horizon_path(plane))
        ]
        return ptk.FileUtils.remove_files(
            paths or [], warn=cls.logger.warning, keep=live
        )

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

    def _measure_targets(self):
        """Stamp ``object_height`` / ``footprint_radius`` from the targets' world bounds
        (the bounding cylinder the model projects)."""
        lo, hi = self._world_bounds()
        self.object_height = max(hi[2] - lo[2], 0.001)
        self.footprint_radius = max(
            0.5 * math.hypot(hi[0] - lo[0], hi[1] - lo[1]), 0.001
        )
        return lo, hi

    def _contact_point(self):
        """The contact empty's world position (the model's base centre), or the measured
        footprint centre on the targets' underside before it exists."""
        if self.contact is not None:
            t = self.contact.matrix_world.translation
            return (float(t.x), float(t.y), float(t.z))
        lo, hi = self._world_bounds()
        return ((lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, lo[2])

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

    def _current_bearing(self):
        """Unit 3D direction from the source to the contact (a sun: its direction), in
        the contact's own frame — the stale check's yardstick. The contact rides under
        the target, so a target turned or carried to another bearing under the source
        reads as a moved source: the silhouette is one direction's projection of the
        target, whichever end moved."""
        import numpy as np

        position, direction = self._source_ray()
        if direction is not None:
            world = np.array(direction, dtype=float)
        else:
            c = self._contact_point()
            world = np.array([c[i] - position[i] for i in range(3)], dtype=float)
        n = float(np.linalg.norm(world))
        if n <= 1e-9:
            return (0.0, 0.0, -1.0)
        # Column-vector convention: world = R @ local, so local = R^T @ world.
        local = self._rigid_contact_frame()[:3, :3].T @ (world / n)
        return tuple(float(v) for v in local)

    # ------------------------------------------------------------------ plane
    def create_shadow_plane(self):
        """Create the unit quad on the XY ground (normal +Z), centred at the footprint, with
        the keyable shadow props (``shadowIntensity`` / ``falloffPower`` / ``maxStretch`` /
        ``fadeHeight`` / ``groundHeight`` / ``opacity``) + the measured constants and canvas
        stamps the drivers read (``basePlaneSize`` / ``objectHeight`` / ``footprintRadius`` /
        ``canvasU0..W1``) and the silhouette bearing stamp."""
        if not self.targets:
            raise ValueError("Target object(s) required")

        lo, hi = self._measure_targets()
        self.plane_size = self.PLANE_SIZE
        cx, cy = (lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5

        self.shadow_plane = self._build_plane(
            f"{self._base}_shadow", self.plane_size, "center"
        )
        self.shadow_plane.location = (cx, cy, self.ground_height + self._ground_lift())

        p = self.shadow_plane
        RigUtils.ensure_custom_prop(p, "shadowIntensity", 1.0, 0.0, 1.0)
        RigUtils.ensure_custom_prop(p, "falloffPower", 1.2, 0.0, 5.0)
        # Cap on the shadow's reach, in object heights (a sun at 9.5 deg).
        RigUtils.ensure_custom_prop(
            p, "maxStretch", ptk.ShadowProjection.DEFAULT_MAX_STRETCH, 0.0, 20.0
        )
        # Rise above the ground at which the shadow has fully faded out.
        RigUtils.ensure_custom_prop(
            p, "fadeHeight", max(2.0 * self.object_height, 0.001), 0.0
        )
        # The fade channel (Maya's RenderOpacity preset: keyable, 0..1).
        RigUtils.ensure_custom_prop(p, self.OPACITY_ATTR, 1.0, 0.0, 1.0)
        # World Z of the ground — a prop the drivers read, not a literal.
        RigUtils.ensure_custom_prop(p, "groundHeight", self.ground_height)
        # Measured constants are read live by the drivers; always (re)stamp to this build's values.
        RigUtils.ensure_custom_prop(p, "basePlaneSize", self.plane_size, 0.0)
        RigUtils.ensure_custom_prop(p, "objectHeight", self.object_height, 0.0)
        RigUtils.ensure_custom_prop(p, "footprintRadius", self.footprint_radius, 0.0)
        for prop, dv in zip(self._CANVAS_PROPS, (-1.0, 1.0, -0.5, 0.5)):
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
    def _source_distance(self):
        """The source's distance from the contact; 0 for a sun (parallel
        rays: distance means nothing to the drawn shape)."""
        position, direction = self._source_ray()
        if direction is not None:
            return 0.0
        c = self._contact_point()
        return math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(c, position)))

    def _stamp_bearing(self, bearing, recursive):
        """Record the unit 3D direction the silhouette was rasterized from, the
        source's distance, and the descendant flag on the plane."""
        p = self.shadow_plane
        if p is None:
            return
        for prop, value in zip(self._BEARING_PROPS, bearing):
            p[prop] = float(value)
        p[self._DISTANCE_PROP] = self._source_distance()
        p[self._RECURSIVE_PROP] = bool(recursive)
        p.update_tag()

    #: |det| of the contact frame's axes below which nothing can be measured in
    #: it (mirror of mayatk's): a uniform scale under ~1e-4.
    _DEGENERATE_FRAME = 1e-12

    def _layout(self):
        """A digest of each target's world matrix in the contact's frame, to
        1e-4: what the silhouette and the map were drawn of
        (:attr:`_LAYOUT_PROP`; mirror of mayatk's -- a digest, since the stamp
        rides the plane into the FBX). ``""`` while the contact is scaled to
        nothing (a set popping in from scale 0): Blender keeps the zero, so the
        frame is singular and nothing can be measured in it -- and the stale
        check runs from Follow Source's handler, where it must not raise."""
        import hashlib

        import numpy as np

        frame = self._contact_frame()
        if abs(np.linalg.det(frame[:3, :3])) < self._DEGENERATE_FRAME:
            return ""
        inverse = np.linalg.inv(frame)
        digest = hashlib.md5()
        for target in self.targets:
            world = np.array(target.matrix_world, dtype=float)
            # + 0.0: a -0.0 that rounds from noise must not read as a move
            digest.update((np.round(inverse @ world, 4) + 0.0).tobytes())
        return digest.hexdigest()

    def _stamp_layout(self):
        if self.shadow_plane is not None:
            self.shadow_plane[self._LAYOUT_PROP] = self._layout()

    def _layout_moved(self):
        """Has a target moved relative to the contact since the silhouette was
        drawn -- a member of a Combined rig carried on its own (a set moved
        whole carries its contact along: nothing moved)? False for a plane
        stamped before the layout was, and while the layout is unknowable
        (:meth:`_layout`'s ``""``)."""
        p = self.shadow_plane
        stamped = p.get(self._LAYOUT_PROP) if p is not None else None
        if not stamped:
            return False
        current = self._layout()
        return bool(current) and stamped != current

    def _refit_layout(self):
        """A Combined rig whose members moved apart: the contact back on the
        set's base, the bounding cylinder re-measured and restamped, so the
        one frame and the one model describe the set as it stands."""
        lo, hi = self._measure_targets()
        if self.contact is not None:
            m = self.contact.matrix_world.copy()
            m.translation = ((lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, lo[2])
            self.contact.matrix_world = m
        p = self.shadow_plane
        p["objectHeight"] = float(self.object_height)
        p["footprintRadius"] = float(self.footprint_radius)
        # the drivers read these props: the depsgraph does not watch the write
        p.update_tag()

    def _stamp_canvas(self, fractions, source_size):
        """Record the canvas fractions the PNG covers (the drivers re-place the plane from
        them) and the source size drawn into it."""
        self.canvas = tuple(float(f) for f in fractions)
        p = self.shadow_plane
        if p is None:
            return
        for prop, value in zip(self._CANVAS_PROPS, self.canvas):
            p[prop] = value
        p["sourceSize"] = float(source_size)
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
        self.texture_path = (
            str(path)
            if path
            else self._free_path(
                self.default_texture_dir(),
                f"{self._base}_shadow.png",
                owners=[self.shadow_plane],
            )
        )
        # Row 0 of the array is the light-side edge; Blender's pixel rows run
        # bottom-up, so it lands on V = 0 — the plane's local -Y (near) edge.
        self.image = self._save_image(
            f"{self._base}_shadow", arr, self.texture_path, flip=False
        )
        # A refresh that does not refit drew into the canvas the plane's
        # stamp denotes; keep that stamp rather than the raster's round trip
        # of it, which a collapsed canvas (a source below the head) cannot
        # re-derive.
        keep = self.canvas if (not refit and self.canvas is not None) else None
        self._stamp_canvas(keep or raster.fractions, source_size)
        self._stamp_bearing(self._current_bearing(), recursive)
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
        mayatk writes for a scene in that project). Created. Never a temp
        folder: a saved .blend would reference a file the temp sweep deletes.
        Mirror of mayatk's.

        Raises:
            ValueError: The file has no project (unsaved, no workspace set).
        """
        from blendertk.node_utils.data_nodes import DataNodes

        d = DataNodes.scene_source_images_dir(create=True)
        if not d:
            raise ValueError(
                "ShadowRig: the file has no project to write its maps into; "
                "save the .blend or set a workspace."
            )
        return d

    # ------------------------------------------------------------------ image IO
    # mayatk reads and writes the rig's PNGs with PIL; blendertk has no such
    # dependency and goes through ``bpy.data.images`` — one datablock per file,
    # so the material samples exactly what was written and a rewrite reaches
    # the viewport without a reload.
    @classmethod
    def _save_image(cls, name, arr, path, *, flip=False):
        """Write the ``(h, w, 4)`` uint8 array *arr* to *path* through the
        ``bpy.data.images`` datablock *name*, and return the datablock.

        An existing image of a different size cannot be resized in place, so
        a new datablock takes over its users (the rig's image node) before it
        is removed -- removed bare, a Recalculate at a new size left the plane
        sampling NO image; a read-only dir / locked file warns and
        keeps the in-memory datablock. Blender's pixel buffer runs BOTTOM-up:
        ``flip=False`` lays row 0 of *arr* on the image's ``V = 0`` edge (the
        silhouette's light-side edge), ``flip=True`` writes *arr* top-down so
        the saved PNG's TOP row is row 0 — what the horizon map's contract
        pins (the map's row 0, the frame's ``b0`` edge, on the top row) and
        what the atlas' top-down pixel rects assume. ``Non-Color``: the maps are DATA (cotangents, occupancy
        bits, a coverage alpha), so the sRGB transform ``Image.pixels`` would
        otherwise apply must not touch them; the silhouette's RGB is black
        either way.
        """
        import numpy as np
        import bpy

        arr = np.asarray(arr)
        h, w = int(arr.shape[0]), int(arr.shape[1])
        img = bpy.data.images.get(name)
        if img is not None and (
            tuple(img.size) != (w, h)
            or (
                img.source == "FILE"
                and not os.path.exists(bpy.path.abspath(img.filepath_raw))
            )
        ):
            # Resolution changed, or the datablock's file is gone (the
            # colour-space write below reloads a file-backed image, which then
            # holds no pixels) -- no in-place resize: the new datablock takes
            # every user first, then the old name.
            old, img = img, bpy.data.images.new(name, w, h, alpha=True)
            old.user_remap(img)
            bpy.data.images.remove(old)
            img.name = name
        if img is None:
            img = bpy.data.images.new(name, w, h, alpha=True)
        # BEFORE the pixel write — the transform is applied on assignment.
        img.colorspace_settings.name = "Non-Color"
        buf = arr[::-1] if flip else arr
        img.pixels.foreach_set((np.asarray(buf, dtype=np.float32) / 255.0).ravel())
        img.update()
        img.filepath_raw = str(path)
        img.file_format = "PNG"
        try:
            img.save()
        except RuntimeError as e:  # read-only dir / locked file
            cls.logger.warning(
                f"Could not save {os.path.basename(str(path))} ({e}); "
                "using the in-memory texture."
            )
        return img

    @staticmethod
    def _read_png(path):
        """The PNG at *path* as a ``(h, w, 4)`` uint8 array, TOP row first —
        the orientation mayatk's PIL reads give, so the atlas arithmetic is
        the same in both twins. Returns None when it cannot be read."""
        import numpy as np
        import bpy

        img = None
        try:
            img = bpy.data.images.load(str(path), check_existing=False)
            img.colorspace_settings.name = "Non-Color"  # data, not colour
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

    @classmethod
    def _texture_size(cls, path):
        """Pixel width of the PNG at *path*, or None (mirror of mayatk's)."""
        import bpy

        if not path or not os.path.exists(path):
            return None
        img = None
        try:
            img = bpy.data.images.load(str(path), check_existing=False)
            return int(img.size[0]) or None
        except RuntimeError:
            return None
        finally:
            if img is not None:
                bpy.data.images.remove(img)

    # ------------------------------------------------------------------ material (unlit transparent)
    def create_material(self):
        """Unlit black Emission mixed with a Transparent BSDF by ``tex.alpha × opacity`` (opacity a
        driven Value node), plus the exporters' inactive output (:meth:`_add_export_output`).
        Reused by name so a preview refresh / rebuild doesn't orphan materials."""
        import bpy

        if self.image is None:
            raise ValueError("Texture not created yet")

        from blendertk.mat_utils._mat_utils import MatUtils

        mat_name = f"{self._base}_shadow_mat"
        mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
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
        self.material = mat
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
        # Legacy-EEVEE transparency knobs; EEVEE-Next (Blender 4.2+) dropped them (alpha is
        # socket-driven via the Transparent/Mix graph), so guard rather than require.
        for attr, val in (("blend_method", "BLEND"), ("shadow_method", "NONE")):
            try:
                setattr(mat, attr, val)
            except (AttributeError, TypeError):
                pass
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

    @classmethod
    def _fade_materials(cls, plane):
        """*plane*'s materials that draw its fade (a Value node named ``opacity``)."""
        return [
            m
            for m in dict.fromkeys(plane.data.materials)
            if m and m.node_tree and m.node_tree.nodes.get("opacity") is not None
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
        held = min(1.0, max(0.0, float(cls._plane_prop(plane, "shadowIntensity", 1.0))))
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
    def _write_planes(cls):
        """The shadow planes the write in progress ships: its scope's
        (``FbxUtils.write_context``), every plane for a write of the whole file
        (mirror of mayatk's). None outside a write, or before it knows its
        scope: its publish (:meth:`export_record`) and the bracket's re-stage
        reach them then. What the export stages and the record's producer
        change, so a plane the write leaves out is never touched."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        ctx = FbxUtils.write_context()
        if ctx is None:
            return []
        if ctx.scope is None:
            return cls.find_shadow_planes()
        return cls.find_shadow_planes(ctx.scope) if ctx.scope else []

    @classmethod
    def stage_preview_fade(cls):
        """The ``shadow_preview_fade`` export stage (``FbxUtils.STAGERS``):
        :meth:`retire_preview_fade` on the planes the write ships
        (:meth:`_write_planes`), never on one it leaves out (mirror of mayatk's).

        Returns:
            The planes moved over.
        """
        planes = cls._write_planes()
        return cls.retire_preview_fade(planes) if planes else []

    @classmethod
    def stage_v2_fade(cls):
        """The ``shadow_v2_fade`` export stage (``FbxUtils.STAGERS``):
        :meth:`retire_v2_fade` on the planes the write ships
        (:meth:`_write_planes`), never on one it leaves out (mirror of mayatk's).

        Returns:
            The planes stripped.
        """
        planes = cls._write_planes()
        return cls.retire_v2_fade(planes) if planes else []

    @classmethod
    def retire_preview_fade(cls, planes=None, *, ctx=None):
        """Move a live plane whose ``opacity`` still mirrors the preview fade (a rig
        built before the move) onto its material: the mirror driver dropped, the
        plane's ``opacity`` the authored value again, the material's fade composed
        over it -- so no write ships the preview as the plane's opacity (mirror of
        mayatk's). One undo step; idempotent, so every export stages it on the
        planes it ships (:meth:`stage_preview_fade`) and the record's producer
        runs it again and says it once (*ctx*).

        Parameters:
            planes: Shadow plane object(s)/name(s); None = every plane.
            ctx (ptk.ExportContext): The report the move is told in; ``None``
                keeps it for the next export's.

        Returns:
            The planes moved over.
        """
        from blendertk.core_utils._core_utils import CoreUtils

        path = f'["{cls.OPACITY_ATTR}"]'
        moved = []
        for plane in cls.find_shadow_planes(planes):
            if not cls.plane_is_live(plane) or plane.library or plane.override_library:
                continue
            ad = plane.animation_data
            if not any(d.data_path == path for d in ad.drivers):
                continue
            with CoreUtils.undo_chunk("Move Shadow Preview Fade"):
                cls._retire_mirror(plane)
                for mat in cls._fade_materials(plane):
                    driver = cls._fade_driver(mat)
                    if driver is None or "op" in driver.driver.variables:
                        continue
                    RigUtils.add_prop_var(driver, "op", plane, path)
                    driver.driver.expression = f"op*({driver.driver.expression})"
                    RigUtils.refresh_drivers([mat.node_tree])
            cls._RETIRED[cls._uid(plane)] = (
                f"{plane.name}: its preview fade moved off the plane's opacity onto "
                "its material, so no write ships it -- every reader evaluates the "
                "fade from the shadows record."
            )
            moved.append(plane)
        if ctx is not None:
            for plane in cls.find_shadow_planes(planes):
                text = cls._RETIRED.pop(cls._uid(plane), None)
                if text:
                    cls._note_once(ctx, "preview_fade", plane, text)
        return moved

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
        for mat in (m for m in plane.data.materials if m and m.node_tree):
            RigUtils.remove_driver(mat.node_tree, cls._MATERIAL_OPACITY_PATH, None)
        group = plane.parent
        if group is not None:
            for name in cls._GROUP_PROPS:
                RigUtils.remove_driver(group, f'["{name}"]', None)
        contact = cls._plane_contact(plane)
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
            if p.library or p.override_library:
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
            for f in range(start, end + 1):
                scene.frame_set(f)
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

    #: What this session already said of a plane, ``(kind, session uid)``:
    #: an authoring publish runs on every dial change, so a lasting condition
    #: is told once (:meth:`_note_once`; mirror of mayatk's).
    _NOTED = set()
    #: Planes whose version 2 fade keys an export stage stripped, by session
    #: uid, to the sentence that says so: told by the record's producer,
    #: whose report the write keeps (a stage runs before the report starts).
    _RETIRED = {}

    @staticmethod
    def _uid(plane):
        """*plane*'s identity this session (its name for a dead pointer)."""
        return getattr(plane, "session_uid", None) or getattr(plane, "name", str(plane))

    @classmethod
    def _note_once(cls, ctx, kind, plane, text):
        """Say *text* once a session for *plane* and *kind*: in *ctx*'s
        report, or as a warning outside an export."""
        key = (kind, cls._uid(plane))
        if key in cls._NOTED:
            return
        cls._NOTED.add(key)
        if ctx is not None:
            ctx.note(text)
        else:
            cls.logger.warning(text)

    @classmethod
    def retire_v2_fade(cls, planes=None, *, ctx=None):
        """Strip a version 2 bake's fade from baked shadow planes (no
        drivers left): its keyed ``["opacity"]`` curves (mirror of mayatk's).
        Under v3 every reader evaluates the fade from the record, so those
        keys would ship it twice (a ``render_effects`` track beside it); the
        plane's ``opacity`` is the authored value again and its viewport
        fade holds at its intensity, as a v3 bake's does (:meth:`_hold_fade`).
        Only a plane whose material follows its ``opacity`` holds such keys
        (:meth:`_follows_opacity`): an ``opacity`` keyed on any other is the
        artist's and stays. One undo step; idempotent, so every export stages
        it on the planes it ships (:meth:`stage_v2_fade`) before any record
        is produced, and the record's producer says it once (*ctx*).

        Parameters:
            planes: Shadow plane object(s)/name(s); None = every plane.
            ctx (ptk.ExportContext): The report the strip is told in;
                ``None`` keeps it for the next export's.

        Returns:
            The planes stripped.
        """
        import blendertk as btk  # bound late: anim_utils ranks above rig_utils

        from blendertk.core_utils._core_utils import CoreUtils

        path = f'["{cls.OPACITY_ATTR}"]'
        retired = []
        for plane in cls.find_shadow_planes(planes):
            if cls.plane_is_live(plane) or plane.library or plane.override_library:
                continue  # a bake strips the drivers; a live fade is its own
            if not cls._follows_opacity(plane) or not any(
                f.data_path == path for f in btk.AnimUtils.get_fcurves([plane])
            ):
                continue  # none, or the artist's keys on a v3 plane
            with CoreUtils.undo_chunk("Retire Shadow Fade Keys"):
                cls._remove_fcurves(plane, path)
                plane[cls.OPACITY_ATTR] = 1.0  # its keys were the fade: authored again
                cls._hold_fade(plane)
            cls._RETIRED[cls._uid(plane)] = (
                f"{plane.name}: its fade keys (a version 2 bake's opacity keys) "
                "were removed -- every reader evaluates the fade from the "
                "shadows record."
            )
            retired.append(plane)
        if ctx is not None:  # what this or an earlier stage stripped, told once
            for plane in cls.find_shadow_planes(planes):
                text = cls._RETIRED.pop(cls._uid(plane), None)
                if text:
                    cls._note_once(ctx, "v2_fade", plane, text)
        return retired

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
            delete_textures: Also remove the silhouette PNG from disk.

        Returns:
            The list of deleted planes' names.
        """
        import bpy

        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        planes = cls.find_shadow_planes(planes)
        deleted = []
        repack = False
        previous = cls._sampled_atlases()
        maps = []  # the deleted rigs' own PNGs (delete_textures)
        for p in planes:
            if p.library or p.override_library:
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
            # dict.fromkeys de-dups: the same material in two mesh slots would
            # otherwise appear twice, and the second pass through the removal
            # loop below would dereference a freed datablock (ReferenceError).
            mats = list(dict.fromkeys(m for m in p.data.materials if m))
            horizon_path = cls._plane_horizon_path(p)
            if delete_textures:
                maps += [cls._plane_texture_path(p), horizon_path]
            # The plane's own tile datablock, which packing displaced out of
            # the material's image node (so the loop below can free it too).
            own_image = cls._plane_own_image(p) if cls.plane_is_atlased(p) else None
            # An atlased rig leaves its tile behind; the survivors repack below.
            atlased = any(cls._packed_in(p, kind) for kind in cls.RIG_TYPES)
            contact = cls._plane_contact(p)
            group = p.parent
            # The contact of targets sharing no parent hangs in the group too.
            if group is not None and not (
                group.type == "EMPTY"
                and group.name.endswith("_shadow_grp")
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
            images = [own_image] if own_image is not None else []
            for mat in mats:
                node = mat.node_tree.nodes.get("shadow_tex") if mat.node_tree else None
                img = getattr(node, "image", None) if node is not None else None
                if img is not None:
                    images.append(img)
                if mat.users == 0:
                    bpy.data.materials.remove(mat)
            # The horizon map's datablock (every rig bakes one): no material
            # holds it, so a rig rebuilt under the same name would write into
            # a datablock whose file is gone.
            if horizon_path:
                wanted = os.path.normcase(os.path.normpath(horizon_path))
                images += [
                    img
                    for img in bpy.data.images
                    if img.filepath_raw
                    and os.path.normcase(os.path.normpath(bpy.path.abspath(img.filepath_raw)))
                    == wanted
                ]
            # De-dup by name: two materials can share an image, and the second
            # remove() would dereference a freed datablock (ReferenceError).
            for block in {b.name: b for b in images}.values():
                if block.users == 0:
                    bpy.data.images.remove(block)
            deleted.append(name)
            repack = repack or atlased
        if maps:
            # A PNG a surviving plane still reads (a duplicated rig shares
            # its maps) stays, and one held open stays, named; the datablock
            # teardown has happened.
            read = [
                p
                for plane in cls.find_shadow_planes()
                for p in (
                    cls._plane_texture_path(plane),
                    cls._plane_horizon_path(plane),
                )
            ]
            ptk.FileUtils.remove_files(maps, warn=cls.logger.warning, keep=read)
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
            for mat in getattr(plane.data, "materials", None) or []:
                if mat is not None:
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
                plane[stamp] = value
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

        names = set(cls._PLANE_VARS.values()) | {
            "basePlaneSize",
            "objectHeight",
            "footprintRadius",
            "sourceSize",
            ShadowPreview.HIDDEN_PROP,
        }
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
            if not (p.library or p.override_library)
        ]
        done = {}
        if not planes:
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
                    cls._read_png(source) if source and os.path.isfile(source) else None
                )
                if pixels is None:
                    cls.logger.warning(
                        f"Not detached: {plane.name} has no silhouette on disk "
                        f"({source or 'no image node'})."
                    )
                    continue
                evaluated = plane.evaluated_get(depsgraph)
                fade = (
                    cls.viewport_fade(plane)
                    if cls.plane_is_live(plane)
                    else cls.plane_fade(plane)
                )
                world = evaluated.matrix_world.copy()
                rgba = np.array(pixels, dtype=np.float32)
                rgba[..., 3] = np.rint(rgba[..., 3] * max(0.0, min(1.0, fade)))
                stem, _ext = os.path.splitext(source)
                path = f"{stem}{suffix}.png"
                image = cls._save_image(
                    os.path.basename(stem) + suffix,
                    rgba.astype(np.uint8),
                    path,
                    flip=True,  # _read_png reads the top row first
                )

                cls._strip_drivers(plane)
                cls._remove_fcurves(plane, f'["{cls.OPACITY_ATTR}"]')
                contact = cls._plane_contact(plane)
                old = list(dict.fromkeys(m for m in plane.data.materials if m))
                names = cls._rig_attr_names()
                for name in names:
                    if name in plane:
                        del plane[name]
                group = plane.parent
                if group is not None and group.name.endswith("_shadow_grp"):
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
                    node = (
                        mat.node_tree.nodes.get("shadow_tex") if mat.node_tree else None
                    )
                    img = getattr(node, "image", None) if node is not None else None
                    if mat.users == 0:
                        bpy.data.materials.remove(mat)
                    if img is not None and img != image and img.users == 0:
                        bpy.data.images.remove(img)
                # The drivers placed it; nothing does now. Where it stood.
                plane.matrix_world = world
                done[plane.name] = path
            if done:
                cls.refresh_export_metadata()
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

    # ------------------------------------------------------------------ export metadata
    @staticmethod
    def _plane_texture_image(plane):
        """The plane material's silhouette image datablock (SSoT; survives retexturing)."""
        for mat in (m for m in plane.data.materials if m and m.node_tree):
            node = mat.node_tree.nodes.get("shadow_tex")
            img = getattr(node, "image", None) if node is not None else None
            if img is not None:
                return img
        return None

    @classmethod
    def _plane_texture_path(cls, plane):
        """Full path of the plane's OWN silhouette PNG (see
        :meth:`_plane_texture_image`). A packed plane's image node names the
        atlas; its tile stays beside it under the stamped ``silhouetteTexture``
        name, which is what Recalculate rewrites and the record carries."""
        import bpy

        img = cls._plane_texture_image(plane)
        bound = (
            bpy.path.abspath(img.filepath_raw)
            if (img is not None and img.filepath_raw)
            else None
        )
        own = cls._plane_prop(plane, cls._SILHOUETTE_PROP, "")
        if own and cls.plane_is_atlased(plane):
            folder = os.path.dirname(bound) if bound else cls.default_texture_dir()
            return os.path.join(folder, own).replace("\\", "/")
        return bound

    @classmethod
    def _plane_own_image(cls, plane):
        """The datablock holding the plane's OWN silhouette — the image node's
        while unpacked, else the one packing displaced (by name, then loaded
        from disk for a rig built in an earlier session)."""
        import bpy

        if not cls.plane_is_atlased(plane):
            return cls._plane_texture_image(plane)
        path = cls._plane_texture_path(plane)
        if not path:
            return None
        img = bpy.data.images.get(os.path.splitext(os.path.basename(path))[0])
        if img is not None:
            return img
        if os.path.exists(path):
            try:
                return bpy.data.images.load(path, check_existing=True)
            except RuntimeError:
                return None
        return None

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
                return contact
        except ReferenceError:
            pass
        if plane.name.endswith("_shadow"):
            base = plane.name[: -len("_shadow")]
            for suffix in (cls._CONTACT_SUFFIX, "_contact"):
                found = bpy.data.objects.get(f"{base}{suffix}")
                if found is not None:
                    return found
        return None

    def _stamp_rig_links(self):
        """Link the plane to its targets (a JSON name list), source and contact (ID-pointer
        props, rename-proof) — the handles the re-attach paths need after the Python instance
        is gone."""
        p = self.shadow_plane
        p[self._TARGETS_PROP] = json.dumps([t.name for t in self.targets])
        p[self._SOURCE_PROP] = self.light
        if self.contact is not None:
            p[self._CONTACT_PROP] = self.contact

    @classmethod
    def _rig_links(cls, plane):
        """``(targets, source)`` the plane was built from; ``([], None)`` for rigs built
        before the stamps."""
        import bpy

        targets = []
        try:
            names = json.loads(plane.get(cls._TARGETS_PROP) or "[]")
        except (TypeError, ValueError):
            names = []
        for name in names:
            o = bpy.data.objects.get(str(name))
            if o is not None:
                targets.append(o)
        source = plane.get(cls._SOURCE_PROP)
        try:
            if not isinstance(source, bpy.types.Object):
                source = None
            else:
                source.name
        except ReferenceError:
            source = None
        return targets, source

    @classmethod
    def _unlinked_reason(cls, plane):
        """Why :meth:`from_plane` finds no rig for *plane*: it was built before
        the links were stamped, or what they link is gone."""
        if plane.get(cls._TARGETS_PROP) is None:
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
        name = plane.name
        base = name[: -len("_shadow")] if name.endswith("_shadow") else name
        rig = cls(targets, name_base=base)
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
        if group is not None and group.name.endswith("_shadow_grp"):
            rig.group = group
        rig.material = next((m for m in plane.data.materials if m), None)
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
        rig = cls.from_plane(plane)
        if rig is None:
            cls.logger.warning(
                f"{plane.name}: {cls._unlinked_reason(plane)}; cannot rebuild."
            )
            return None
        if recursive is None:
            recursive = bool(plane.get(cls._RECURSIVE_PROP, True))
        if texture_res is None:
            texture_res = cls._texture_size(rig.texture_path)
            if (
                not texture_res
                and rig.image is not None
                and not cls.plane_is_atlased(plane)
            ):
                texture_res = int(rig.image.size[0]) or None
            texture_res = texture_res or 512
        targets = [t for t in rig.targets if t is not None]
        source = rig.light
        if not targets or source is None:
            cls.logger.warning(
                f"{plane.name}: its targets or source are gone; cannot rebuild."
            )
            return None
        ground = rig.ground_height
        rig_type = rig.rig_type
        horizon = cls._horizon_params(plane)
        atlased = cls.plane_is_atlased(plane)
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        previewed = ShadowPreview.is_attached(plane)
        # The maps only this plane reads are held aside: the new maps take their
        # names, where each Rebuild wrote <name>_1, _2... beside them and left
        # them on disk, and a failed build puts them back.
        with ptk.FileUtils.held_aside(cls._own_maps(plane)):
            cls.delete_rigs([plane])
            rebuilt = cls.create(
                targets,
                texture_res=texture_res,
                source_name=source.name,
                recursive=recursive,
                ground_height=ground,
                rig_type=rig_type,
                horizon_size=horizon.get("size"),
                horizon_spans=horizon.get("spans"),
            )
        if atlased:
            # The rig left its atlas on delete; a rebuilt rig rejoins it.
            cls.pack_atlas([rebuilt.shadow_plane])
        if previewed and rebuilt.rig_type == "horizon":
            # Display state follows the rig: the delete stood the preview
            # down, the rebuilt plane gets it back.
            cls._reattach_preview(rebuilt.shadow_plane)
        return rebuilt

    @classmethod
    def _own_maps(cls, plane):
        """The maps *plane* reads that no other plane does: its silhouette and
        horizon map, unless a duplicated rig shares one. Mirror of mayatk's."""

        def maps(each):
            paths = (cls._plane_texture_path(each), cls._plane_horizon_path(each))
            return [p for p in paths if p]

        def key(path):
            return os.path.normcase(os.path.abspath(path))

        others = {
            key(p)
            for each in cls.find_shadow_planes()
            if each != plane
            for p in maps(each)
        }
        return [p for p in maps(plane) if key(p) not in others]

    @classmethod
    def silhouette_is_stale(cls, plane, *, degrees=None, distance=None):
        """Has the source moved past *degrees* (default :attr:`_STALE_BEARING_DEG`) from
        the direction the plane's silhouette was rasterized from -- a target turned or
        carried under the source counts the same, the direction being measured in the
        contact's frame -- or, with *distance*, in or out by more than that fraction of
        the distance it was drawn at (a positional source only)? False when unknowable
        (a rig built before the stamps, or a contact scaled to nothing)."""
        rig = cls.from_plane(plane)
        if rig is None or any(plane.get(k) is None for k in cls._BEARING_PROPS):
            return False
        if rig._layout_moved():
            return True  # a member of a Combined rig carried on its own
        stamped = [float(plane.get(k)) for k in cls._BEARING_PROPS]
        if math.hypot(*stamped) < 1e-6:
            return True  # never rasterized against a source
        current = rig._current_bearing()
        if math.hypot(*current) < 1e-6:
            return False  # the contact scaled to nothing: unknowable, as its layout
        turned = ptk.MathUtils.get_angle_from_two_vectors(current, stamped)
        limit = cls._STALE_BEARING_DEG if degrees is None else float(degrees)
        if math.degrees(turned) > limit:
            return True
        if distance is None:
            return False
        was = float(plane.get(cls._DISTANCE_PROP) or 0.0)
        if was <= 1e-9:
            return False  # a sun, or stamped before the distance was
        return abs(rig._source_distance() - was) / was > float(distance)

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
    def auto_recalculate_enabled(cls):
        """Is Follow Source on?"""
        return bool(cls._auto_on)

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
    def _auto_fire(cls):
        cls._auto_pending = False
        if cls._auto_on:
            cls.recalculate_stale()
        return None  # a one-shot timer

    @classmethod
    def recalculate_stale(cls, planes=None):
        """Recalculate the silhouettes (of *planes*, default all) whose source moved past
        the Follow Source thresholds; the rest are left alone. Returns the planes re-rendered."""
        stale = [
            p
            for p in cls.find_shadow_planes(planes)
            if cls.silhouette_is_stale(
                p,
                degrees=cls.AUTO_RECALCULATE_DEG,
                distance=cls.AUTO_RECALCULATE_DISTANCE,
            )
        ]
        if not stale:
            return []
        done = cls.refresh_silhouette(stale)
        # the re-render moved nothing, but the rigs' nodes are re-read
        for plane in done:
            targets, source = cls._rig_links(plane)
            cls._watch_nodes([source, *targets])
        return done

    @classmethod
    def _reattach_preview(cls, plane):
        """Put a standing horizon preview back on *plane* after its map or
        the plane itself was rebuilt (mirror of mayatk's). A refusal (a
        headless session, or the map gone) is a warning, never an error:
        the rig's own operation already succeeded and display state must
        not undo it."""
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        try:
            ShadowPreview.attach(plane)
        except ValueError as error:
            cls.logger.warning(
                f"{plane.name}: the horizon preview was not restored: {error}"
            )

    @classmethod
    def refresh_silhouette(cls, planes=None, size=None, refit=None):
        """Re-rasterize shadow planes' silhouettes from their source's CURRENT position,
        overwriting each plane's PNG (and image datablock) in place — the Recalculate action,
        mirror of mayatk's. Works off the stamps, so it needs no Python instance.

        Args:
            planes: Shadow plane object(s)/name(s); None refreshes every stamped plane.
            size: Texture resolution; None keeps each plane's current size.
            refit: Fit the canvas to the new projection and restamp the plane (its drivers
                re-place it). None = yes for a live rig, no for a baked one — its keys already
                place the plane, so the PNG is drawn into the canvas those keys describe.

        Returns:
            The list of planes whose silhouette was rewritten.
        """
        from blendertk.rig_utils.shadow_rig.shadow_preview import ShadowPreview

        refreshed = []
        for plane in cls.find_shadow_planes(planes):
            rig = cls.from_plane(plane)
            if rig is None:
                cls.logger.warning(
                    f"{plane.name}: {cls._unlinked_reason(plane)}, so its silhouette "
                    "is not recalculated."
                )
                continue
            # The plane's OWN tile, never the atlas its image node names while
            # packed: the raster overwrites this file and the tile is then
            # copied into the atlas in place.
            path = cls._plane_texture_path(plane)
            packed = cls._packed_tile_size(plane)
            if packed and size and size != packed:
                cls.logger.warning(
                    f"{plane.name}: packed in the shadow atlas at {packed} px, so it "
                    f"is drawn at {packed} px, not {size}; to change its size, unpack "
                    "it, recalculate, and pack it again."
                )
            res = packed or size or cls._texture_size(path)
            if not res and rig.image is not None and not cls.plane_is_atlased(plane):
                res = int(rig.image.size[0]) or None
            recursive = bool(plane.get(cls._RECURSIVE_PROP, True))
            fit = cls.plane_is_live(plane) if refit is None else bool(refit)
            if fit and rig._layout_moved():
                rig._refit_layout()
            rig.create_silhouette_texture(
                size=res or 512, recursive=recursive, path=path, refit=fit
            )
            if cls.plane_is_atlased(plane):
                # The tile is rewritten in place; the plane keeps sampling the
                # atlas, so nothing else repacks.
                cls._write_atlas_tile(plane, "projected")
            if cls._horizon_params(plane):
                # Every rig's map depends on the geometry, not the source: re-bake
                # only when what it is baked from changed since.
                params = cls._horizon_params(plane)
                rig.bake_horizon(
                    size=params.get("size"),
                    spans=params.get("spans"),
                    only_if_changed=True,
                )
                if cls._packed_in(plane, "horizon"):
                    cls._write_atlas_tile(plane, "horizon")
                if ShadowPreview.is_attached(plane):
                    # The overlay samples the map datablock every draw; a
                    # re-attach only matters when the bake recreated it.
                    cls._reattach_preview(plane)
            refreshed.append(plane)
        if refreshed:
            cls.refresh_export_metadata()
        return refreshed

    @classmethod
    def export_record(cls, ctx):
        """The ``shadows`` record for this file, or ``None`` when it
        has no shadow planes -- the ``ptk.SceneRecords.SHADOWS`` producer
        (``FbxUtils.PRODUCERS``, mirror of mayatk's).  It reads the planes'
        stamps, and writes one kind of file: every plane carries its horizon
        map (v3), so a plane with none has it baked here, and an export
        re-bakes one whose targets' geometry changed (:meth:`bake_horizon_maps`).
        A plane that still has none (its targets gone) is left out, and one
        whose map could not be re-baked ships the map it has: each said once
        a session in the export's report (``ctx.note``).  A live plane's
        preview fade is moved off its ``opacity`` and a version 2 bake's fade
        keys are stripped first, each said once in the report
        (:meth:`retire_preview_fade`, :meth:`retire_v2_fade`).  The payload
        joins Unity-side by GameObject name:

        ``{"version": 4, "planes": [...]}``

        with one :meth:`plane_record` per plane, every length in meters at
        the write's unit (the ``version`` is stamped by the declaration).
        Warns about planes whose silhouette was rasterized from a bearing the
        source has since left (Recalculate fixes it; a silhouette is never
        rewritten here -- an export must not redraw the project's textures
        behind the user).

        Parameters:
            ctx (ptk.ExportContext): The export's decisions: its ``scope``
                (a scoped export names the export set's planes alone -- the
                record is ``export_scoped``: a plane it leaves out ships its
                silhouette with nothing to bind it to), ``mode`` and the
                meters one Blender unit is in its file (``ctx.unit``, the
                scene's without a writer); its report takes the notes.
                For one plane's payload call :meth:`plane_record` instead.

        Returns:
            ptk.Record | None: The record, or ``None`` when there is no plane
            (the publisher then clears the channel).
        """
        if ctx.scope is not None and not ctx.scope:
            return None  # find_shadow_planes reads an empty scope as the file
        planes = cls.find_shadow_planes(ctx.scope)
        if not planes:
            return None
        # The retirements change the file: on the planes this write ships alone
        # (:meth:`_write_planes`) -- never in an authoring publish, nor in the
        # snapshot's whole-file pass, which must leave the file as the scoped
        # run did.
        shipped = (
            {cls._uid(p) for p in cls._write_planes()}
            if ctx.mode != ctx.AUTHORING
            else set()
        )
        staged = [p for p in planes if cls._uid(p) in shipped]
        if staged:
            cls.retire_preview_fade(staged, ctx=ctx)
            cls.retire_v2_fade(staged, ctx=ctx)
        cls.bake_horizon_maps(planes, missing_only=ctx.mode == ctx.AUTHORING, ctx=ctx)
        # Meters per Blender unit in the written file: the stamps are Blender
        # units, the record meters (the frame).
        unit = ctx.unit(cls.unit_scale)
        records = []
        stale = []
        for plane in planes:
            record = cls.plane_record(plane, unit)
            if "horizon" not in record:
                cls._note_once(ctx, "left_out", plane, cls._left_out_note(plane))
                continue
            records.append(record)
            if cls.silhouette_is_stale(plane):
                stale.append(plane.name)
        if not records:
            return None
        if stale:
            cls.logger.warning(
                "Shadow silhouette rasterized from a bearing the source has since "
                f"left: {', '.join(stale)}. Press Recalculate Silhouette (or "
                "ShadowRig.refresh_silhouette) before exporting."
            )
        return ptk.SceneRecords.SHADOWS.make({"planes": records})

    @classmethod
    def _left_out_note(cls, plane, cause=None):
        """What an export says of *plane*, left out of the shadows record with
        no horizon map: why none was baked (*cause*, the bake's own error)
        and what to do."""
        failed = f": {cause}" if cause else ""
        if plane.library or plane.override_library:
            why = (
                f"(it is linked, and none can be baked here{failed}). Bake its "
                "map in its library file."
            )
        else:
            why = (
                f"(none could be baked{failed}). Rebuild the rig, or Detach it "
                "into a plain plane."
            )
        return (
            "Left out of the shadows record, with no horizon map: "
            f"{plane.name} {why}"
        )

    @classmethod
    def refresh_export_metadata(cls):
        """Republish the ``shadows`` channel on the ``data_export``
        carrier from the file's shadow planes.

        The authoring-time publish of :meth:`export_record` (create / bake /
        delete), committed through ``FbxUtils.publish_authored``; the Scene
        Exporter runs the producer itself (``FbxUtils.PRODUCERS``), and a
        non-exporter write ships the authoring-time state.  Clears the channel
        when the file has no shadow planes (no empty carrier left behind).

        Returns:
            The published JSON string, or None when cleared.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        ctx = ptk.ExportContext(mode=ptk.ExportContext.AUTHORING)
        record = cls.export_record(ctx)
        for note in ctx.notes:  # an authoring publish's report is the log
            cls.logger.warning(note)
        # What the commit stored; one it refused is said there, left as stored.
        return FbxUtils.publish_authored({ptk.SceneRecords.SHADOWS: record}).published(
            ptk.SceneRecords.SHADOWS
        )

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
    def _plane_prop(cls, plane, name, default=None):
        """A stamped custom property's value, or *default* when unstamped."""
        try:
            value = plane.get(name)
        except ReferenceError:
            return default
        return default if value is None else value

    @classmethod
    def plane_record(cls, plane, unit_scale=None):
        """One plane's ``shadows`` v4 record (the engine contract in
        ``pythontk/docs/reference/formats/shadow_planes.md``): the join key, the source and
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
        unit = cls.unit_scale() if unit_scale is None else float(unit_scale)
        prop = cls._plane_prop
        tex = cls._plane_texture_path(plane)
        _, source = cls._rig_links(plane)
        contact = cls._plane_contact(plane)
        directional = source is not None and cls.source_is_directional(source)
        # A positional source's size is a length; a sun's is its angle.
        size = float(prop(plane, "sourceSize", 0.0) or 0.0)
        height = float(prop(plane, "objectHeight", 0.0))

        def metres(value):
            return round(float(value) * unit, 6)

        record = {
            "name": plane.name,
            "intensity": round(float(prop(plane, "shadowIntensity", 1.0)), 4),
            "source": source.name if source is not None else "",
            "source_type": "directional" if directional else "point",
            "source_size": 0.0 if directional else metres(size),
            "source_angle": round(size, 6) if directional else 0.0,
            "follow_source": bool(prop(plane, cls.FOLLOW_ATTR, True)),
            "contact": contact.name if contact is not None else "",
            "ground": metres(prop(plane, "groundHeight", 0.0)),
            "radius": metres(prop(plane, "footprintRadius", 0.0)),
            "height": metres(height),
            "max_stretch": round(
                float(
                    prop(plane, "maxStretch", ptk.ShadowProjection.DEFAULT_MAX_STRETCH)
                ),
                6,
            ),
            "falloff_power": round(
                float(
                    prop(
                        plane, "falloffPower", ptk.ShadowProjection.DEFAULT_FALLOFF_POWER
                    )
                ),
                6,
            ),
            "fade_height": metres(prop(plane, "fadeHeight", 2.0 * height)),
            # A length, one centimeter whatever the scene's unit: the preview's
            # driver ramps over it too (:meth:`_drivers_model`).
            "source_ramp": ptk.ShadowRecord.SOURCE_RAMP,
            "canvas": [
                round(float(prop(plane, p, d)), 6)
                for p, d in zip(cls._CANVAS_PROPS, ptk.ShadowConformance.CANVAS)
            ],
        }
        horizon = cls._horizon_params(plane, unit)
        if horizon:
            record["horizon"] = horizon
        silhouette = ptk.ShadowRecord.silhouette(
            tex,
            cls.plane_type(plane) == "projected",
            atlas=prop(plane, cls._ATLAS_TEX_PROP, ""),
            atlas_rect=cls._read_rect(plane, cls._ATLAS_RECT_PROPS),
        )
        if silhouette:
            record["silhouette"] = silhouette
        return record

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

    # ------------------------------------------------------------------ rig type
    @classmethod
    def plane_type(cls, plane):
        """The rig type stamped on *plane* (``projected`` for a rig built
        before the stamp existed): an authoring choice, which the record
        states as its silhouette's ``draw``."""
        value = cls._plane_prop(plane, cls._TYPE_PROP, "") or cls.RIG_TYPES[0]
        return value if value in cls.RIG_TYPES else cls.RIG_TYPES[0]

    @classmethod
    def _read_rect(cls, plane, props):
        """A stamped ``(scaleX, scaleY, offsetX, offsetY)`` rect, identity when
        unstamped."""
        return [
            round(float(cls._plane_prop(plane, p, d)), 6)
            for p, d in zip(props, (1.0, 1.0, 0.0, 0.0))
        ]

    @staticmethod
    def _stamp_rect(plane, props, rect):
        for name, value in zip(props, rect):
            plane[name] = float(value)

    @staticmethod
    def _stamp_pixel_rect(plane, props, rect):
        for name, value in zip(props, rect):
            plane[name] = int(value)

    # ------------------------------------------------------------- horizon map
    def _recursive_flag(self):
        if self.shadow_plane is None:
            return True
        return bool(self._plane_prop(self.shadow_plane, self._RECURSIVE_PROP, True))

    def _contact_frame(self):
        """The contact empty's world matrix — the horizon map's frame: origin
        at the contact, axes the target's own."""
        import numpy as np

        node = self.contact if self.contact is not None else self.targets[0]
        return np.array(node.matrix_world, dtype=float)

    def _rigid_contact_frame(self):
        """:meth:`_contact_frame` with the scale taken out: the axes (the
        matrix's columns, Blender's convention) normalised, the origin kept.
        The contact empty is parented under the target and inherits its
        scale, while every consumer of the map -- the previews, Unity, the
        viewer -- normalises the frame's axes; a map baked in the scaled
        frame read heights and distances divided by that scale (mirror of
        mayatk's, measured there)."""
        import numpy as np

        frame = self._contact_frame()
        rigid = frame.copy()
        for i in range(3):
            length = float(np.linalg.norm(frame[:3, i]))
            if length > 1e-12:
                rigid[:3, i] = frame[:3, i] / length
        return rigid

    def horizon_output_path(self):
        """``<base>_horizon.png`` beside the silhouette, or its first free
        ``_<k>`` spelling (:meth:`_free_path`): never another file's map."""
        folder = (
            os.path.dirname(self.texture_path)
            if self.texture_path
            else self.default_texture_dir()
        )
        return self._free_path(
            folder, f"{self._base}_horizon.png", owners=[self.shadow_plane]
        )

    def bake_horizon(self, size=None, spans=None, path=None, *, only_if_changed=False):
        """Bake the targets' height-field shadow map
        (``pythontk.ShadowHorizon``) in the contact empty's frame and write it
        beside the silhouette as ``<base>_horizon.png``; stamps the record's
        ``horizon`` block. Every rig type carries one (shadows v3): the engine
        marches the map per frame from the source object, so the outline
        follows a runtime light; the rig's type only says whether a reader
        draws the silhouette instead (``projected``) or keeps it as the
        fallback (``horizon``).

        Parameters:
            size, spans: Footprint pixels per side and solid spans per
                column; ``ShadowHorizon``'s measured defaults when None.
            path: Write here instead of beside the silhouette.
            only_if_changed: Skip the bake when its key
                (``ShadowHorizon.bake_key``: the targets in the contact's
                frame, the ground, the size and spans) matches the stamped
                one (Recalculate).

        Returns:
            The PNG path.
        """
        import numpy as np

        meshes = self._gather_world_meshes(self._recursive_flag())
        if not meshes:
            raise ValueError("No mesh geometry found on the target(s).")
        # Blender's matrix_world is the column-vector convention (M @ v), so
        # the row-stacked points multiply by the inverse's TRANSPOSE (Maya's
        # row-vector matrices multiply by the inverse itself).
        inverse = np.linalg.inv(self._rigid_contact_frame())
        local = []
        for pts, tris in meshes:
            hom = np.hstack([pts, np.ones((len(pts), 1))])
            local.append(((hom @ inverse.T)[:, :3], tris))
        contact = self._contact_point()
        ground_pt = (
            np.array([contact[0], contact[1], self.ground_height, 1.0]) @ inverse.T
        )
        bake = {
            "ground": float(ground_pt[2]),
            "up": 2,  # Blender is Z-up (Maya passes up=1)
            "size": int(size or ptk.ShadowHorizon.DEFAULT_SIZE),
            "spans": int(spans or ptk.ShadowHorizon.DEFAULT_SPANS),
        }
        digest = ptk.ShadowHorizon.bake_key(local, **bake)
        plane = self.shadow_plane
        current = self._plane_prop(plane, self._HORIZON_HASH_PROP, "")
        if (
            only_if_changed
            and current == digest
            and self.horizon_path
            and os.path.exists(self.horizon_path)
        ):
            return self.horizon_path
        hmap = ptk.ShadowHorizon.bake(local, **bake)
        # A re-bake writes over the rig's own map, wherever its name landed.
        own = self._plane_horizon_path(plane) if plane is not None else None
        self.horizon_path = str(path or own or self.horizon_output_path()).replace(
            "\\", "/"
        )
        os.makedirs(os.path.dirname(self.horizon_path) or ".", exist_ok=True)
        # flip: the contract pins the PNG's TOP row to the map's row 0 (the
        # frame's b0 edge).
        self._save_image(
            f"{self._base}_horizon", hmap.to_rgba(), self.horizon_path, flip=True
        )
        plane[self._HORIZON_TEX_PROP] = os.path.basename(self.horizon_path)
        for name, value in zip(
            self._HORIZON_INT_PROPS, (hmap.size, hmap.spans, hmap.levels)
        ):
            plane[name] = int(value)
        for name, value in zip(
            self._HORIZON_FLOAT_PROPS, (*hmap.bounds, hmap.height_scale)
        ):
            plane[name] = float(value)
        if plane.get(self._HORIZON_RECT_PROPS[0]) is None:
            self._stamp_rect(plane, self._HORIZON_RECT_PROPS, (1.0, 1.0, 0.0, 0.0))
        plane[self._HORIZON_HASH_PROP] = digest
        self.logger.info(
            f"Baked horizon map: {self.horizon_path} ({hmap.size} px footprint, "
            f"{hmap.spans} spans)"
        )
        return self.horizon_path

    @classmethod
    def bake_horizon_maps(cls, planes=None, *, missing_only=False, ctx=None):
        """Bake the horizon map of each of *planes* that has none -- and,
        unless *missing_only*, re-bake one whose inputs changed since (the
        stamped ``ShadowHorizon.bake_key``: ``bake_horizon(only_if_changed=True)``).
        Mirror of mayatk's. A packed plane's atlas tile is rewritten in place.

        Every plane carries its map (shadows v3), so :meth:`export_record`
        runs this first; a bake is ~0.05 s. A plane whose map cannot be
        re-baked (its targets gone) keeps the map it has, said once a session
        in *ctx*'s report; one with none is named in a warning outside an
        export (an export names it as left out).

        Parameters:
            planes: Shadow plane object(s)/name(s); None = every plane.
            missing_only: Bake only the planes with no map on disk (an
                authoring-time publish), skipping the geometry hash.
            ctx (ptk.ExportContext): The export whose report takes the
                notes; ``None`` warns instead.

        Returns:
            The planes whose map was (re)written.
        """
        baked = []
        for plane in cls.find_shadow_planes(planes):
            params = cls._horizon_params(plane)
            path = cls._plane_horizon_path(plane)
            has_map = bool(params) and bool(path) and os.path.exists(path)
            if missing_only and has_map:
                continue
            rig = cls.from_plane(plane)
            before = cls._plane_prop(plane, cls._HORIZON_HASH_PROP, "")
            try:
                if rig is None:
                    raise ValueError(cls._unlinked_reason(plane))
                rig.bake_horizon(
                    size=params.get("size"),
                    spans=params.get("spans"),
                    only_if_changed=has_map,
                )
            except (ValueError, RuntimeError, OSError) as error:
                if has_map:
                    cls._note_once(
                        ctx,
                        "rebake",
                        plane,
                        f"{plane.name}: its horizon map could not be re-baked "
                        f"({error}); it ships the map of its last bake, which may "
                        "not match its targets.",
                    )
                elif ctx is None:
                    cls.logger.warning(f"{plane.name}: no horizon map baked: {error}")
                else:
                    # Said here, with its cause: the record leaves the plane
                    # out, and its own note (once a session) could only guess.
                    note = cls._left_out_note(plane, error)
                    cls._note_once(ctx, "left_out", plane, note)
                continue
            if not has_map or cls._plane_prop(plane, cls._HORIZON_HASH_PROP, "") != before:
                if cls._packed_in(plane, "horizon"):
                    cls._write_atlas_tile(plane, "horizon")
                baked.append(plane)
        return baked

    @classmethod
    def _plane_horizon_path(cls, plane):
        """The plane's own horizon PNG (beside its silhouette), or None."""
        name = cls._plane_prop(plane, cls._HORIZON_TEX_PROP, "")
        if not name:
            return None
        tex = cls._plane_texture_path(plane)
        folder = os.path.dirname(tex) if tex else cls.default_texture_dir()
        return os.path.join(folder, name).replace("\\", "/")

    @classmethod
    def _horizon_params(cls, plane, unit=1.0):
        """The record's ``horizon`` block from the stamps, whatever the rig's
        type; ``{}`` for a rig not baked yet. Its lengths (``bounds``,
        ``height_scale``) are the stamps' Blender units times *unit*: meters
        per Blender unit for the record, 1 for the rig's own reads."""
        if not cls._plane_prop(plane, cls._HORIZON_TEX_PROP, ""):
            return {}
        ints = [int(cls._plane_prop(plane, p, 0) or 0) for p in cls._HORIZON_INT_PROPS]
        floats = [
            float(cls._plane_prop(plane, p, 0.0) or 0.0) * unit
            for p in cls._HORIZON_FLOAT_PROPS
        ]
        atlas = cls._plane_prop(plane, cls._HORIZON_ATLAS_PROP, "")
        return ptk.ShadowHorizon.record(
            texture=atlas or cls._plane_prop(plane, cls._HORIZON_TEX_PROP, ""),
            size=ints[0],
            spans=ints[1],
            bounds=floats[:4],
            height_scale=floats[4],
            frame_a=cls.HORIZON_FRAME[0],
            frame_b=cls.HORIZON_FRAME[1],
            rect=cls._read_rect(plane, cls._HORIZON_RECT_PROPS),
        )

    # ------------------------------------------------------------------- atlas
    @classmethod
    def plane_is_atlased(cls, plane):
        """True while the plane samples the shared silhouette atlas."""
        return bool(cls._plane_prop(plane, cls._ATLAS_TEX_PROP, ""))

    @classmethod
    def _atlased_planes(cls):
        """Every plane still sampling an atlas (silhouette or horizon)."""
        return [
            p
            for p in cls.find_shadow_planes()
            if any(cls._packed_in(p, kind) for kind in cls.RIG_TYPES)
        ]

    @classmethod
    def _packed_in(cls, plane, kind):
        """Is *plane* currently sampling the *kind* atlas?"""
        prop = cls._ATLAS_TEX_PROP if kind == "projected" else cls._HORIZON_ATLAS_PROP
        return bool(cls._plane_prop(plane, prop, ""))

    @classmethod
    def _clear_atlas_stamps(cls, plane, kind):
        """Take *plane* out of the *kind* atlas: identity rect, and for the
        silhouette its own UVs and image node back."""
        if kind == "projected":
            own = cls._plane_own_image(plane)
            cls._set_plane_uvs(plane, (1.0, 1.0, 0.0, 0.0))
            plane[cls._ATLAS_TEX_PROP] = ""
            cls._stamp_rect(plane, cls._ATLAS_RECT_PROPS, (1.0, 1.0, 0.0, 0.0))
            cls._rebind_image(plane, own)
        else:
            plane[cls._HORIZON_ATLAS_PROP] = ""
            cls._stamp_rect(plane, cls._HORIZON_RECT_PROPS, (1.0, 1.0, 0.0, 0.0))

    @classmethod
    def _repack_atlased(cls, previous):
        """Rewrite the atlases from the planes that are still packed — after a
        rig is deleted or unpacked — and remove each of *previous* (this
        file's atlases before the change, :meth:`_sampled_atlases`) that
        nothing samples any more, with its datablock. Only ever this file's
        own: a project's files share its texture folder, and the fixed atlas
        name this once removed was as likely another file's."""
        import bpy

        atlased = cls._atlased_planes()
        out = cls.pack_atlas(atlased) if atlased else {}
        for kind, path in previous.items():
            if kind in out:
                continue
            ptk.FileUtils.remove_files([path], warn=cls.logger.warning)
            img = bpy.data.images.get(os.path.splitext(cls.ATLAS_BASENAMES[kind])[0])
            if img is not None and img.users == 0:
                bpy.data.images.remove(img)
        return out

    @classmethod
    def _sampled_atlases(cls):
        """``{kind: path}`` -- the atlas of each kind this file's planes
        sample now (one per kind: :meth:`pack_atlas` packs them together)."""
        out = {}
        for plane in cls._atlased_planes():
            for kind in cls.RIG_TYPES:
                prop = cls._HORIZON_ATLAS_PROP
                if kind == "projected":
                    prop = cls._ATLAS_TEX_PROP
                name = cls._plane_prop(plane, prop, "")
                if name and kind not in out:
                    tex = cls._plane_texture_path(plane)
                    folder = os.path.dirname(tex) if tex else cls.default_texture_dir()
                    out[kind] = os.path.join(folder, name).replace("\\", "/")
        return out

    @classmethod
    def _free_path(cls, folder, file_name, owners=()):
        """``<folder>/<file_name>``, or the first ``<stem>_<k>`` spelling a
        new map may take: never a file another of this file's planes reads,
        nor one on disk that none of them reads. A project's files share its
        texture folder, so such a file is another file's for all this one can
        tell: writing over it replaced that file's shadow, and a cleanup then
        deleted it. ``ptk.FileDependencies.free_path`` with no writer record,
        so a file this file stopped reading is passed over too; the
        references are this host's. Mirror of mayatk's.

        Parameters:
            folder: The folder the map goes in.
            file_name: The name it takes when free (``Box_shadow.png``).
            owners: The planes this write replaces the maps of: a name only
                they read stays theirs to overwrite (Recalculate).
        """
        import bpy

        refs = []
        for plane in cls.find_shadow_planes():
            img = cls._plane_texture_image(plane)
            bound = (
                bpy.path.abspath(img.filepath_raw)
                if (img is not None and img.filepath_raw)
                else None
            )
            own = (cls._plane_texture_path(plane), cls._plane_horizon_path(plane))
            for path in (bound, *own):
                if path:
                    refs.append((plane.name, path))
        refs.extend(("", path) for path in cls._sampled_atlases().values())
        return ptk.FileDependencies.free_path(
            folder, file_name, refs, [p.name for p in owners if p is not None]
        )

    @classmethod
    def _atlas_path(cls, kind, folder=None, sampled=None):
        """The *kind* atlas a pack writes: the one this file's planes sample
        (*sampled*: :meth:`_sampled_atlases`, read now when None), else the
        first free spelling of :attr:`ATLAS_BASENAMES` in *folder*
        (:meth:`_free_path`) -- never another file's atlas."""
        sampled = cls._sampled_atlases() if sampled is None else sampled
        if sampled.get(kind):
            return sampled[kind]
        folder = folder or cls.default_texture_dir()
        return cls._free_path(folder, cls.ATLAS_BASENAMES[kind])

    @classmethod
    def _set_plane_uvs(cls, plane, rect):
        """Remap the quad's unit UVs into *rect* (undoing the rect they were
        last remapped into), so a fallback viewer samples the tile with no
        transform at all — the mirror of mayatk's ``polyEditUV`` pass."""
        layers = getattr(plane.data, "uv_layers", None)
        uv = (layers.get("UVMap") or layers.active) if layers else None
        if uv is None:
            return
        prev = (
            cls._read_rect(plane, cls._ATLAS_RECT_PROPS)
            if cls.plane_is_atlased(plane)
            else [1.0, 1.0, 0.0, 0.0]
        )
        sx, sy, ox, oy = (float(v) for v in rect)
        for loop in uv.data:
            u, v = float(loop.uv[0]), float(loop.uv[1])
            unit_u = round((u - prev[2]) / prev[0]) if prev[0] else 0
            unit_v = round((v - prev[3]) / prev[1]) if prev[1] else 0
            loop.uv = (ox + unit_u * sx, oy + unit_v * sy)

    @classmethod
    def _rebind_image(cls, plane, image):
        """Point the plane material's ``shadow_tex`` node at *image* (the
        atlas while packed, the plane's own tile once unpacked)."""
        if image is None:
            return
        for mat in (m for m in plane.data.materials if m and m.node_tree):
            node = mat.node_tree.nodes.get("shadow_tex")
            if node is not None:
                node.image = image

    @classmethod
    def pack_atlas(cls, planes=None, *, gutter=None):
        """Pack the file's shadow tiles into one atlas per kind — every plane's
        silhouette into ``shadow_atlas_projected.png`` and every horizon rig's
        map block into ``shadow_atlas_horizon.png`` — beside the tiles.

        A packed plane keeps its own PNG (Recalculate rewrites the tile in
        place through :meth:`_write_atlas_tile`), has its quad UVs remapped
        into its inset rect and its image node pointed at the atlas, and
        carries the rect in its record (``atlas`` / ``horizon.rect``) so the
        engines batch and instance planes that share a type. Any plane already
        packed is repacked with *planes* — the atlas is one file, and a partial
        repack would move rects out from under the others.

        Parameters:
            planes: The planes to pack (all when None).
            gutter: Texels inset on every side of a published rect
                (``ShadowAtlas.GUTTER`` when None).

        Returns:
            ``{kind: atlas path}`` for the kinds that packed anything.
        """
        gutter = ptk.ShadowAtlas.GUTTER if gutter is None else int(gutter)
        # None = every plane; an explicit empty sequence = none of them (the
        # repack paths pass exactly the planes that must stay packed).
        pool = list(cls.find_shadow_planes(planes) if planes or planes is None else [])
        pool += cls._atlased_planes()
        # bpy objects have no ordering — dedup and order by name (mayatk sorts
        # its node strings), so the same set packs the same way every time.
        by_name = {p.name: p for p in pool}
        planes = [by_name[n] for n in sorted(by_name)]
        # Read before an orphan's stamps clear: this file's atlases are the
        # files a repack rewrites, or removes when nothing is left in one.
        sampled = cls._sampled_atlases()
        out = {}
        for kind in cls.RIG_TYPES:
            members, orphans = [], []
            for plane in planes:
                if kind == "projected":
                    tex = cls._plane_texture_path(plane)
                elif cls.plane_type(plane) == "horizon":
                    tex = cls._plane_horizon_path(plane)
                else:
                    tex = None
                if tex and os.path.exists(tex):
                    members.append((plane, tex))
                elif cls._packed_in(plane, kind):
                    # Its tile is gone (deleted, or the rig came from another
                    # project): leaving the stamps would aim its UVs at a rect
                    # the repack hands to a different plane — a shadow wearing
                    # someone else's shape. Drop it out of the atlas instead.
                    orphans.append(plane)
            for plane in orphans:
                cls._clear_atlas_stamps(plane, kind)
                cls.logger.warning(
                    f"{plane.name}: its "
                    f"{'silhouette' if kind == 'projected' else 'horizon map'} PNG is "
                    "missing, so it was dropped from the atlas — Recalculate "
                    "Silhouette rewrites it, then Pack Atlas re-joins it."
                )
            if not members:
                # Only this file's own atlas goes: a free name is one nothing
                # on disk holds.
                ptk.FileUtils.remove_files(
                    [sampled.get(kind)], warn=cls.logger.warning
                )
                continue
            atlas_path = cls._atlas_path(
                kind, os.path.dirname(members[0][1]), sampled=sampled
            )
            tiles = {}
            for plane, tex in members:
                pixels = cls._read_png(tex)
                if pixels is not None:
                    tiles[plane.name] = pixels
                elif cls._packed_in(plane, kind):
                    # Present but unreadable — the same hazard as a missing
                    # tile, so it leaves the atlas the same way.
                    cls._clear_atlas_stamps(plane, kind)
                    cls.logger.warning(
                        f"{plane.name}: its "
                        f"{'silhouette' if kind == 'projected' else 'horizon map'} PNG "
                        "could not be read, so it was dropped from the atlas — "
                        "Recalculate Silhouette rewrites it, then Pack Atlas "
                        "re-joins it."
                    )
            if not tiles:
                continue
            members = [(p, t) for p, t in members if p.name in tiles]
            # A horizon map is addressed by TEXEL (the shader fetches, never
            # filters), so its published rect is the block's exact rect: the
            # gutter inset that protects a silhouette's bilinear taps would
            # shift every texel address by the inset.
            atlas, rects, pixel_rects = ptk.ShadowAtlas.pack(
                tiles, gutter=0 if kind == "horizon" else gutter
            )
            image = cls._save_image(
                os.path.splitext(cls.ATLAS_BASENAMES[kind])[0],
                atlas,
                atlas_path,
                flip=True,
            )
            base = os.path.basename(atlas_path)
            for plane, tex in members:
                name = plane.name
                if kind == "projected":
                    cls._set_plane_uvs(plane, rects[name])
                    plane[cls._SILHOUETTE_PROP] = os.path.basename(tex)
                    plane[cls._ATLAS_TEX_PROP] = base
                    cls._stamp_rect(plane, cls._ATLAS_RECT_PROPS, rects[name])
                    cls._stamp_pixel_rect(
                        plane, cls._ATLAS_PIXEL_PROPS, pixel_rects[name]
                    )
                    cls._rebind_image(plane, image)
                else:
                    plane[cls._HORIZON_ATLAS_PROP] = base
                    cls._stamp_rect(plane, cls._HORIZON_RECT_PROPS, rects[name])
                    cls._stamp_pixel_rect(
                        plane, cls._HORIZON_PIXEL_PROPS, pixel_rects[name]
                    )
            out[kind] = atlas_path
        if planes:
            cls.refresh_export_metadata()
        return out

    @classmethod
    def unpack_atlas(cls, planes=None):
        """Undo :meth:`pack_atlas` for *planes* (all when None): unit UVs, the
        image node back on the plane's own PNG, the rect stamps cleared.
        Returns the planes that were unpacked."""
        done = []
        previous = cls._sampled_atlases()
        for plane in cls.find_shadow_planes(planes):
            touched = False
            for kind in cls.RIG_TYPES:
                if cls._packed_in(plane, kind):
                    cls._clear_atlas_stamps(plane, kind)
                    touched = True
            if touched:
                done.append(plane)
        if done:
            # The survivors' atlas is rewritten without the leavers.
            cls._repack_atlased(previous)
            cls.refresh_export_metadata()
        return done

    @classmethod
    def _packed_tile_size(cls, plane):
        """The silhouette's packed width in pixels while *plane* samples the
        atlas (a tile is square), else None: a Recalculate draws at it, since
        the tile is rewritten in place into its rect."""
        if not cls.plane_is_atlased(plane):
            return None
        _row0, _row1, col0, col1 = (
            int(cls._plane_prop(plane, p, 0) or 0) for p in cls._ATLAS_PIXEL_PROPS
        )
        return (col1 - col0) or None

    @classmethod
    def _write_atlas_tile(cls, plane, kind):
        """Rewrite one packed tile in place from the plane's own PNG and return
        the atlas path (no repack: the rect is the stamped one). With the PNG
        or the atlas gone from disk, or unreadable, it cannot, and says so: the
        plane keeps showing the atlas as it was (mirror of mayatk's)."""
        if kind == "projected":
            tex, props, atlas_name = (
                cls._plane_texture_path(plane),
                cls._ATLAS_PIXEL_PROPS,
                cls._plane_prop(plane, cls._ATLAS_TEX_PROP, ""),
            )
        else:
            tex, props, atlas_name = (
                cls._plane_horizon_path(plane),
                cls._HORIZON_PIXEL_PROPS,
                cls._plane_prop(plane, cls._HORIZON_ATLAS_PROP, ""),
            )
        if not (tex and atlas_name):
            return None
        atlas_path = os.path.join(os.path.dirname(tex), atlas_name)
        atlas = cls._read_png(atlas_path) if os.path.exists(atlas_path) else None
        tile = cls._read_png(tex) if os.path.exists(tex) else None
        unread = [p for p, px in ((tex, tile), (atlas_path, atlas)) if px is None]
        if unread:
            cls.logger.warning(
                f"{plane.name}: its packed tile was not rewritten, "
                f"{ptk.StrUtils.listed(unread)} missing or unreadable; the plane "
                "shows the atlas as it was. Pack Atlas rebuilds it."
            )
            return None
        rect = tuple(int(cls._plane_prop(plane, p, 0) or 0) for p in props)
        ptk.ShadowAtlas.write_tile(atlas, rect, tile)
        image = cls._save_image(
            os.path.splitext(cls.ATLAS_BASENAMES[kind])[0],
            atlas,
            atlas_path,
            flip=True,
        )
        if kind == "projected":
            # The rewritten datablock reaches the viewport through the node;
            # re-point it in case the file was reopened with a differently
            # named atlas datablock (mayatk re-sets the file node's path here).
            cls._rebind_image(plane, image)
        return atlas_path

    # ------------------------------------------------------------------ orchestration
    @classmethod
    def create(
        cls,
        targets,
        light_pos=None,
        texture_res=512,
        *,
        source_name=DEFAULT_SOURCE_NAME,
        recursive=True,
        mode="orbit",
        ground_height=0.0,
        rig_type="projected",
        horizon_size=None,
        horizon_spans=None,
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
        (``pythontk.ShadowHorizon``'s measured defaults when None).

        Note: a failed build rolls itself back — every datablock created up to
        the failure (including a source empty this call created) and any
        half-written texture are removed before the exception re-raises
        (mirror of mayatk's node-diff rollback).
        """
        import bpy

        rig = cls(
            targets=targets,
            ground_height=ground_height,
            mode=mode,
            source_name=source_name,
        )
        if not rig.targets:
            raise ValueError("Shadow Rig needs at least one target object.")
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
                f"{rig._base}_shadow_grp", children=[rig.shadow_plane]
            )
            # Targets sharing no parent: the contact hangs in the rig's own
            # group (at the world origin), so it ships with the plane.
            if rig.contact.parent is None:
                RigUtils.parent_keep_transform(rig.contact, rig.group)
            rig._stamp_rig_links()
            rig.setup_drivers()
            # Follow Source, when it is on: either end of the projection.
            rig._watch_nodes([rig.light, *rig.targets])
            if rig_type not in cls.RIG_TYPES:
                raise ValueError(
                    f"rig_type {rig_type!r} is not one of {cls.RIG_TYPES}."
                )
            # Every rig carries its horizon map (shadows v3); the type is the
            # silhouette's draw choice.
            rig.rig_type = rig_type
            rig.shadow_plane[cls._TYPE_PROP] = rig_type
            # A Horizon rig draws its map, so its failed bake fails the build; a
            # Projected one draws its silhouette and is built without it, warned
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
            ptk.FileUtils.remove_files(
                (rig.texture_path, rig.horizon_path), warn=cls.logger.warning
            )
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
            f"Shadow rig '{rig._base}' ({rig.mode}) — plane {rig.shadow_plane.name}, "
            f"source {rig.light.name}, texture {rig.texture_path}"
        )
        return rig

    @classmethod
    def create_for_sources(cls, targets, sources, **kwargs):
        """One shadow rig per source — N lights cast N shadows (mirror of mayatk's).

        Each source gets its own plane, drivers, and silhouette PNG, named
        ``<target>_<source>_shadow`` for any source but the default ``shadow_source``
        (which keeps the plain ``<target>_shadow``). ``kwargs`` pass through to :meth:`create`.
        """
        names = [str(s) for s in ptk.make_iterable(sources) if str(s).strip()]
        if not names:
            names = [cls.DEFAULT_SOURCE_NAME]
        kwargs.pop("source_name", None)
        return [cls.create(targets, source_name=name, **kwargs) for name in names]

    @classmethod
    def create_horizon_for_sources(cls, targets, sources, **kwargs):
        """:meth:`create_for_sources` for the ``horizon`` rig type."""
        kwargs["rig_type"] = "horizon"
        return cls.create_for_sources(targets, sources, **kwargs)

    @classmethod
    def create_per_object(cls, targets, sources, **kwargs):
        """One rig per target per source — the panel's *Per object* planes.

        Each object gets its own contact, quad, tile and record (a table with
        props on it is a *Combined* rig instead); ``kwargs`` pass through to
        :meth:`create`. Returns the rigs, targets-major.
        """
        rigs = []
        for target in ptk.make_iterable(targets):
            rigs.extend(cls.create_for_sources([target], sources, **kwargs))
        return rigs
