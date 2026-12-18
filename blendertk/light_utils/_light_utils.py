# !/usr/bin/python
# coding=utf-8
"""Light utilities — the world-environment (HDRI) helpers behind the HDR Manager panel
(mirror of mayatk's ``light_utils`` skydome workflow: set an HDR map, drive its
intensity/rotation/visibility, query the current state).

Maya's version manages an Arnold aiSkyDomeLight; here the same contract rides the world
shader (Environment Texture → Background → World Output, with a Mapping node for rotation).
Nodes are found-or-created by fixed names so repeated calls update in place.

``import bpy`` is deferred into the call bodies (no import side effects).
"""

import math
import os

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils

# Fixed node names — the update-in-place handles for the world-HDRI rig.
_ENV_NODE = "btk_hdri_env"
_MAPPING_NODE = "btk_hdri_mapping"
_COORD_NODE = "btk_hdri_coords"

# Name prefix (and delete handle) for lights built from fixture geometry.
_FIXTURE_LIGHT_PREFIX = "btk_fixture_"

# "argument not supplied" sentinel — lets an explicit ``None`` keep its own meaning
# ("no world") where the default means "ask the scene". See LightUtils.world_emits.
_SCENE_WORLD = object()


class _LightUtilsInternal(object):
    """Internal helpers for LightUtils."""

    @staticmethod
    def _as_objects(objects):
        """Normalize refs / names / a single item to a list of objects (missing -> None)."""
        import bpy

        if objects is None:
            return []
        if isinstance(objects, str) or not hasattr(objects, "__iter__"):
            objects = [objects]
        return [bpy.data.objects.get(o) if isinstance(o, str) else o for o in objects]

    @staticmethod
    def _world_corners(obj):
        """The object's bounding-box corners in world space."""
        from mathutils import Vector

        return [obj.matrix_world @ Vector(c) for c in obj.bound_box]

    @staticmethod
    def _world_center(obj):
        """Center of the object's world-space bounding box."""
        from mathutils import Vector

        corners = _LightUtilsInternal._world_corners(obj)
        return sum(corners, Vector((0.0, 0.0, 0.0))) / len(corners)

    @staticmethod
    def _scene_center():
        """World bounding-box center of the scene's meshes, or the origin: what
        an ``auto`` aim points at (mayatk's ``_scene_center``), so a ceiling
        plate faces down and a wall plate inward with no per-object setup --
        a coplanar set's own center lies in its own plane."""
        import bpy
        from mathutils import Vector

        corners = [
            corner
            for o in bpy.context.scene.objects
            if o.type == "MESH"
            for corner in _LightUtilsInternal._world_corners(o)
        ]
        if not corners:
            return Vector((0.0, 0.0, 0.0))
        low = [min(c[i] for c in corners) for i in range(3)]
        high = [max(c[i] for c in corners) for i in range(3)]
        return Vector([(a + b) / 2.0 for a, b in zip(low, high)])

    @staticmethod
    def _world_node_tree(create=True):
        """The scene world's node tree (creating the world / enabling nodes when needed)."""
        import bpy

        scene = bpy.context.scene
        world = scene.world
        if world is None:
            if not create:
                return None
            world = bpy.data.worlds.new("World")
            scene.world = world
        if not create:
            return world.node_tree
        # Through the one ``use_nodes`` gate: on 4.x a world can carry a tree
        # while nodes are off, and the renderer ignores it there -- the caller
        # would edit nodes, report success, and still render flat.
        from blendertk.mat_utils._mat_utils import MatUtils

        return MatUtils.get_node_tree(world, create=True)

    @staticmethod
    def _node(nt, name, type_):
        """Find-or-create a node by fixed name (recreated if the type doesn't match)."""
        n = nt.nodes.get(name)
        if n is not None and n.bl_idname != type_:
            nt.nodes.remove(n)
            n = None
        if n is None:
            n = nt.nodes.new(type_)
            n.name = name
        return n


class LightUtils(_LightUtilsInternal):
    """Namespace mirror of mayatk's ``light_utils`` (helpers also exposed module-level)."""

    @staticmethod
    def set_world_hdri(
        filepath=None,
        strength=None,
        rotation=0.0,
        visible=True,
        intensity=None,
        exposure=None,
    ):
        """Set (or update) the world environment from an HDR image.

        Parameters:
            filepath (str/None): Image to load. None keeps the currently assigned map and
                only updates the levels (raises ValueError when nothing is assigned yet).
            strength (float/None): Background strength (linear light multiplier). Ignored when
                *intensity* or *exposure* is given (below). Defaults to 1.0 when none of the
                three are given.
            rotation (float): Environment rotation around Z, in degrees.
            visible (bool): When False the environment still lights the scene but the render
                background goes transparent (``film_transparent`` — engine-agnostic).
            intensity (float/None): Linear multiplier, mirroring mayatk's Arnold
                ``aiSkyDomeLight.intensity``. Combines with *exposure* as
                ``strength = intensity * 2**exposure`` — Blender's world has a single scalar
                Strength, so this pair is stored as custom properties on the world datablock
                purely so :func:`get_world_hdri` can round-trip them back out (e.g. for a
                panel's live scene-state resync) instead of collapsing to a flat strength.
            exposure (float/None): Photographic stops (log2), mirroring Arnold's ``aiExposure``.

        Returns:
            (bpy.types.World) the scene world.
        """
        import bpy

        nt = _LightUtilsInternal._world_node_tree()
        env = _LightUtilsInternal._node(nt, _ENV_NODE, "ShaderNodeTexEnvironment")
        mapping = _LightUtilsInternal._node(nt, _MAPPING_NODE, "ShaderNodeMapping")
        coords = _LightUtilsInternal._node(nt, _COORD_NODE, "ShaderNodeTexCoord")
        bg = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBackground"), None)
        out = next(
            (n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputWorld"), None
        )
        if bg is None:
            bg = nt.nodes.new("ShaderNodeBackground")
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputWorld")

        if filepath:
            env.image = bpy.data.images.load(
                os.path.abspath(os.path.expanduser(filepath)), check_existing=True
            )
        elif env.image is None:
            raise ValueError("No HDR map assigned yet — a filepath is required.")

        nt.links.new(coords.outputs["Generated"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], env.inputs["Vector"])
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

        mapping.inputs["Rotation"].default_value[2] = math.radians(rotation)

        # intensity/exposure (when given) take precedence over a flat strength; either way both
        # are stashed on the world so a later get_world_hdri() reports the same split back.
        if intensity is not None or exposure is not None:
            intensity = 1.0 if intensity is None else intensity
            exposure = 0.0 if exposure is None else exposure
        else:
            intensity = 1.0 if strength is None else strength
            exposure = 0.0
        bg.inputs["Strength"].default_value = ptk.LightStatement.level(intensity, exposure)
        bpy.context.scene.render.film_transparent = not visible

        world = bpy.context.scene.world
        world["btk_hdri_intensity"] = intensity
        world["btk_hdri_exposure"] = exposure
        return world

    @staticmethod
    def get_world_hdri():
        """The current world-HDRI state as a dict (``filepath``/``strength``/``intensity``/
        ``exposure``/``rotation``/``visible``), or None when no btk-managed environment map is
        set.

        ``intensity``/``exposure`` come from the custom properties :func:`set_world_hdri` stashes
        on the world (falling back to ``strength``/``0.0`` when absent — e.g. an environment set
        by external means) so a caller can round-trip the Arnold-style split back into its UI
        instead of only ever seeing the flat, collapsed ``strength``.
        """
        import bpy

        nt = _LightUtilsInternal._world_node_tree(create=False)
        if nt is None:
            return None
        env = nt.nodes.get(_ENV_NODE)
        if env is None or env.image is None:
            return None
        mapping = nt.nodes.get(_MAPPING_NODE)
        bg = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBackground"), None)
        strength = bg.inputs["Strength"].default_value if bg else 1.0
        world = bpy.context.scene.world
        return {
            "filepath": bpy.path.abspath(env.image.filepath),
            "strength": strength,
            "intensity": world.get("btk_hdri_intensity", strength)
            if world
            else strength,
            "exposure": world.get("btk_hdri_exposure", 0.0) if world else 0.0,
            "rotation": (
                math.degrees(mapping.inputs["Rotation"].default_value[2])
                if mapping
                else 0.0
            ),
            "visible": not bpy.context.scene.render.film_transparent,
        }

    @staticmethod
    def set_world_ray_visibility(diffuse=None, glossy=None):
        """Toggle whether the world environment contributes to **diffuse** / **glossy** lighting — the
        Cycles (boolean) analog of Arnold's ``aiDiffuse`` / ``aiSpecular`` skydome contribution
        (float in Maya). Only the given components change (``None`` = leave as-is).

        Cycles-only (EEVEE has no per-world ray visibility). Returns the applied ``{diffuse, glossy}``
        state, or ``None`` when there's no world / ``cycles_visibility`` is unavailable.
        """
        import bpy

        world = bpy.context.scene.world
        cv = getattr(world, "cycles_visibility", None) if world else None
        if cv is None:
            return None
        if diffuse is not None:
            cv.diffuse = bool(diffuse)
        if glossy is not None:
            cv.glossy = bool(glossy)
        return {"diffuse": cv.diffuse, "glossy": cv.glossy}

    @staticmethod
    def get_world_ray_visibility():
        """The world's diffuse/glossy ray-visibility as ``{diffuse, glossy}``, or ``None`` (no world /
        not Cycles)."""
        import bpy

        world = bpy.context.scene.world
        cv = getattr(world, "cycles_visibility", None) if world else None
        if cv is None:
            return None
        return {"diffuse": cv.diffuse, "glossy": cv.glossy}

    @staticmethod
    def set_world_importance_resolution(resolution):
        """Set the world environment's importance-sampling **map resolution** — the Cycles analog of
        Arnold's skydome importance-sampling Resolution.

        Setting a positive value switches the world to manual sampling (``world.cycles.sampling_method
        = 'MANUAL'``) and applies ``sample_map_resolution``; a falsy value (0/None) restores automatic
        sampling (``'AUTOMATIC'``), where Cycles sizes the map itself. Cycles-only (EEVEE has no world
        sampling map). Returns the applied resolution (``None`` when automatic, or when there's no
        world / ``world.cycles`` is unavailable off-Cycles).
        """
        import bpy

        world = bpy.context.scene.world
        cw = getattr(world, "cycles", None) if world else None
        if cw is None:
            return None
        if resolution and resolution > 0:
            cw.sampling_method = "MANUAL"
            cw.sample_map_resolution = int(resolution)
            return cw.sample_map_resolution
        cw.sampling_method = "AUTOMATIC"
        return None

    @staticmethod
    def get_world_importance_resolution():
        """The world's importance-sampling map resolution when in **manual** mode, else ``None``
        (automatic sampling / no world / not Cycles). Companion to
        :func:`set_world_importance_resolution`."""
        import bpy

        world = bpy.context.scene.world
        cw = getattr(world, "cycles", None) if world else None
        if cw is None:
            return None
        return int(cw.sample_map_resolution) if cw.sampling_method == "MANUAL" else None

    @staticmethod
    def clear_world_hdri():
        """Remove the btk-managed HDRI environment (env / mapping / coord nodes) from the world.

        Blender analog of mayatk's ``HdrManager.clear`` (which deletes the skydome + file /
        place2d network): drops only the nodes this module creates, leaving any Background → World
        Output the user had. Returns True when a managed environment was present and cleared,
        False when there was nothing to clear.
        """
        nt = _LightUtilsInternal._world_node_tree(create=False)
        if nt is None:
            return False
        removed = False
        for name in (_ENV_NODE, _MAPPING_NODE, _COORD_NODE):
            node = nt.nodes.get(name)
            if node is not None:
                nt.nodes.remove(node)
                removed = True
        return removed

    @staticmethod
    def world_emits(world=_SCENE_WORLD) -> bool:
        """True when *world* can light a render/bake (a non-black background).

        The world is Cycles' analog of an ``aiSkyDomeLight``, so "is anything lit here?"
        cannot be answered from the ``LIGHT`` objects alone -- an HDRI-only scene has none.
        Omitting *world* asks about the scene's; passing ``None`` explicitly means "no world"
        and is answered False (the two must stay distinguishable -- a caller forwarding a
        possibly-``None`` ``scene.world`` would otherwise silently re-query the scene).

        Deliberately CONSERVATIVE, because callers use it to decide whether to warn: anything
        it cannot read statically (a linked Strength/Color -- HDRI texture, driver, node
        group) counts as lit rather than risk crying "unlit" at a correctly lit setup. The
        one exception is a readable zero strength, which is definitive -- no color, however
        it is driven, emits through it.
        """
        import bpy

        if world is _SCENE_WORLD:
            scene = getattr(bpy.context, "scene", None)
            world = getattr(scene, "world", None) if scene is not None else None
        if world is None:
            return False
        # Note ``use_nodes`` is NOT consulted: it is deprecated on 5.x (where it is pinned
        # True, so it decides nothing) and removed in 6.0 (where READING it would raise).
        # The tree's presence is the one test that holds on every supported version -- and
        # the flat-color fallback below is live, not dead: on the 4.x we also support a
        # world can genuinely carry no tree.
        node_tree = world.node_tree
        if node_tree is None:
            return any(c > 0.0 for c in world.color)
        for node in node_tree.nodes:
            if node.type not in {"BACKGROUND", "EMISSION"}:
                continue
            strength = node.inputs.get("Strength")
            color = node.inputs.get("Color")
            if strength is None:
                continue
            # Test the definitive zero BEFORE the linked-input escape hatch below, or an
            # HDRI plugged into a strength-0 background would read as lit.
            if not strength.is_linked and strength.default_value <= 0.0:
                continue
            if strength.is_linked or color is None or color.is_linked:
                return True
            if any(c > 0.0 for c in color.default_value[:3]):
                return True
        return False

    # ------------------------------------------------------------------ fixture lights

    @staticmethod
    @CoreUtils.undoable
    def lights_from_geometry(
        objects=None,
        power=100.0,
        color=(1.0, 1.0, 1.0),
        direction="auto",
        offset=0.01,
        spread=None,
        prefix=_FIXTURE_LIGHT_PREFIX,
        diffuse_only=True,
        *,
        # Keyword-only, and appended rather than grouped beside the parameters they
        # read with (*kelvin* with *color*, *toward* with *direction*): inserting
        # them there would silently rebind every positional caller of a published
        # signature, and the ``*`` keeps that true if anything is added later.
        kelvin=None,
        toward=None,
        intensity=None,
        cluster="object",
    ):
        """Create a real area light matched to each light-fixture *mesh*.

        Takes mayatk's call too -- ``lights_from_geometry(None, intensity=,
        kelvin=, offset=, cluster=)``, what a panel shared by both hosts
        passes -- and is one undo step.

        An emissive map is an **appearance**, not a light source: it makes a fixture look
        lit without emitting anything an artist can aim, color-temperature or re-time, and
        driving a bake from emissive geometry instead couples the room's illumination to a
        texture's exposure. This builds actual lights from the fixture geometry that is
        already correctly placed and sized in the scene, so a module authored without
        lights (a StingrayPBS/IBL scene exports none) can be lit for a bake without
        re-authoring it upstream.

        Each light is an **area** light matched to the fixture's plate: the mesh's thinnest
        bounding axis is taken as the emitting normal, the other two become the light's
        width and height, and the light is placed clear of the plate's own half-thickness
        plus *offset* along the emission direction, so it never sits inside its own
        housing (where that housing would block it and the room would bake dark).

        The box is the **world-axis-aligned** bounding box, so a fixture rotated off the
        world axes gets a light that is correctly placed and powered but axis-aligned in
        size and aim — fine for the architectural case this exists for (ceiling and wall
        plates), wrong for a raked or angled fitting. Pass an explicit *direction* for
        those, or author real lights upstream.

        Parameters:
            objects: Fixture meshes (refs or names); ``None``: the selection.
            power: Radiant power per light, in Watts.
            intensity: (keyword-only) mayatk's name for the light's intensity:
                given, it is the *power* (Watts here; Maya's is unitless).
            color: Light RGB (a tint on top of *kelvin* when both are given).
            kelvin: (keyword-only) Color temperature. ``None`` leaves the light white.
                Office troffers are 3500-4100K, which against a warm interior is the
                cue that most decides whether a bake reads as a room or as CG. Needs
                Blender >= 4.2; silently ignored on older builds (no such property).
            direction: ``"auto"`` aims each light along its thin axis toward *toward* —
                a ceiling panel points down, a wall panel points inward, with no
                per-object setup. Pass an explicit ``(x, y, z)`` to force one direction
                for all of them.
            toward: (keyword-only) World point the plates should face. Defaults to the
                center of the scene's meshes (mayatk's rule): the room, so ceiling AND
                wall fixtures aim correctly in the same call. (The center of *objects*
                alone is **ambiguous for a coplanar set** — a ceiling grid's own center
                lies in the ceiling.)
            offset: Meters of clearance between the fixture's surface and the light.
            spread: Beam spread in degrees (``None`` keeps Blender's 180° default).
            prefix: Name prefix, also the handle :meth:`remove_lights` deletes by.
            diffuse_only: Drop the light's specular contribution (the default, as
                mayatk's ``emit_specular`` defaults off): a baked specular highlight is
                locked to the baking viewpoint and reads as a smudge from every other
                angle. The light stays an ordinary one to switch it back on.
            cluster: (keyword-only) mayatk's face-cluster mode (``"shell"`` /
                ``"object"`` / ``"face"``), accepted for signature parity: Blender's
                emitters are whole meshes, which is mayatk's ``"object"`` for a mesh.

        Returns:
            (list) names of the light objects created.
        """
        import bpy
        from mathutils import Vector

        if objects is None:
            objects = CoreUtils.selected_objects()
        if intensity is not None:
            power = intensity
        meshes = []
        for o in _LightUtilsInternal._as_objects(objects):
            if o is not None and o.type == "MESH":
                meshes.append(o)
        if not meshes:
            return []

        centers = {o.name: _LightUtilsInternal._world_center(o) for o in meshes}
        if toward is None:
            reference = _LightUtilsInternal._scene_center()
        else:
            reference = Vector(toward)

        created = []
        for obj in meshes:
            corners = _LightUtilsInternal._world_corners(obj)
            minimum = [min(c[i] for c in corners) for i in range(3)]
            maximum = [max(c[i] for c in corners) for i in range(3)]
            # The plate arithmetic -- thin axis, rectangle, coplanar-aim guard and
            # housing clearance -- is the same in every host, so it lives in
            # pythontk rather than once here and again in mayatk's twin.
            plate = ptk.PlateEmitter.from_bounds(
                minimum,
                maximum,
                toward=reference if direction == "auto" else None,
                offset=offset,
                up_axis=2,
            )
            size_x, size_y = plate.size
            if direction == "auto":
                normal = Vector(plate.normal)
                location = Vector(plate.position)
            else:
                normal = Vector(direction).normalized()
                thickness = maximum[plate.axis] - minimum[plate.axis]
                location = centers[obj.name] + normal * (
                    thickness * 0.5 + float(offset)
                )

            data = bpy.data.lights.new(f"{prefix}{obj.name}", type="AREA")
            data.energy = float(power)
            data.color = tuple(color)[:3]
            if kelvin and hasattr(data, "use_temperature"):
                # Blender >= 4.2 owns the blackbody conversion; *color* stays a tint on
                # top of it. Rolling our own Kelvin->RGB would be a second, worse copy
                # of a conversion the renderer already agrees with.
                data.use_temperature = True
                data.temperature = float(kelvin)
            data.shape = "RECTANGLE"
            data.size = max(size_x, 1e-4)
            data.size_y = max(size_y, 1e-4)
            if spread is not None:
                data.spread = math.radians(float(spread))
            if diffuse_only:
                data.specular_factor = 0.0

            light = bpy.data.objects.new(f"{prefix}{obj.name}", data)
            light.location = location
            # An area light emits along its local -Z, so aim that at the emission normal.
            light.rotation_euler = normal.to_track_quat("-Z", "Y").to_euler()
            bpy.context.scene.collection.objects.link(light)
            created.append(light.name)

        return created

    @staticmethod
    def remove_lights(prefix=_FIXTURE_LIGHT_PREFIX):
        """Delete the light objects :meth:`lights_from_geometry` created; return their names."""
        import bpy

        removed = []
        for obj in [o for o in bpy.data.objects if o.type == "LIGHT"]:
            if not obj.name.startswith(prefix):
                continue
            data = obj.data
            removed.append(obj.name)
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and data.users == 0:
                bpy.data.lights.remove(data)
        return removed

    @classmethod
    def set_world_environment(
        cls,
        hdri=None,
        strength=1.0,
        color=None,
        rotation=0.0,
    ) -> str:
        """Light the world with an equirect HDRI, or a flat ambient color.

        Thin adapter over :meth:`set_world_hdri` (which owns the managed env / mapping /
        coord node rig and the HDR Manager panel's contract) -- this only adds the no-HDRI
        flat-ambient fallback and a description string for the bake log.

        The world matters to a bridged bake because a Maya scene lit by StingrayPBS IBL
        brings across **no lighting at all**: the cubemaps (``TEX_diffuse_cube.dds`` /
        ``TEX_specular_cube.dds``) are neither exported by FBX nor loadable by Blender as a
        world. The HDRI supplied here stands in for them -- as *ambient*, alongside the
        scene's real lights, not as a replacement for them.

        Parameters:
            hdri: Equirect ``.hdr`` / ``.exr``. ``None`` -> flat *color* ambient.
            strength: World multiplier.
            color: Flat background RGB when no *hdri*. Defaults to near-black.
            rotation: Environment rotation around Z, in degrees.

        Returns:
            A short human-readable description of what was applied (for logs / the footer).
        """
        if hdri:
            if not os.path.isfile(hdri):
                # Never silent: a mistyped HDRI path that quietly becomes flat ambient is
                # a black bake the artist cannot explain.
                raise FileNotFoundError(f"Environment HDRI not found: {hdri}")
            cls.set_world_hdri(hdri, strength=strength, rotation=rotation)
            return f"HDRI {os.path.basename(hdri)} @ {strength}"

        cls.clear_world_hdri()
        # Find-or-create the world AND its tree through the one helper that owns that
        # dance -- hand-rolling it here duplicated the logic and, worse, wrote the
        # deprecated ``use_nodes`` UNGUARDED (removed in Blender 6.0; the helper only
        # touches it when there is genuinely no tree, which 5.x worlds never hit).
        nt = _LightUtilsInternal._world_node_tree(create=True)
        background = next(
            (n for n in nt.nodes if n.type == "BACKGROUND"), None
        ) or nt.nodes.new("ShaderNodeBackground")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None)
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputWorld")
        if not background.outputs["Background"].links:
            nt.links.new(background.outputs["Background"], out.inputs["Surface"])
        rgb = tuple(color or (0.02, 0.02, 0.024))[:3]
        background.inputs["Color"].default_value = (*rgb, 1.0)
        background.inputs["Strength"].default_value = float(strength)
        return f"flat ambient {rgb} @ {strength}"

    @staticmethod
    def scale_light_energy(multiplier, lights=None):
        """Multiply the energy of light objects, returning ``{name: new_energy}``.

        Relative, not absolute, because the use case is *correcting units rather than
        authoring them*: a light that crossed an FBX from another DCC arrives with its
        intensity translated by that DCC's exporter and the importer's own guess, and
        the two rarely agree on watts. The artist's relative brightnesses are intact --
        it is the overall scale that needs a dial -- so a multiplier keeps the lighting
        design and fixes only what the crossing got wrong. ``1.0`` is a no-op.

        Distinct from :meth:`lights_from_geometry` (which CREATES lights at an explicit
        wattage) and from :meth:`set_emission_strength` (an appearance, not a light).

        Parameters:
            multiplier: Factor applied to each light's ``data.energy``.
            lights: Light objects or names. ``None`` -> every light in the file.

        Returns:
            ``{object name: energy after scaling}`` -- empty when there is nothing to
            scale, so a caller can report "no lights" without a second query.
        """
        import bpy

        import pythontk as ptk

        if lights is None:
            targets = [o for o in bpy.data.objects if o.type == "LIGHT"]
        else:
            targets = []
            for light in ptk.make_iterable(lights):
                obj = bpy.data.objects.get(light) if isinstance(light, str) else light
                if obj is not None and obj.type == "LIGHT":
                    targets.append(obj)

        scaled, seen = {}, set()
        for obj in targets:
            data = obj.data
            # Lights can share a datablock (a linked duplicate); scaling is relative,
            # so touching one twice would COMPOUND rather than repeat.
            if data.name_full not in seen:
                seen.add(data.name_full)
                data.energy = float(data.energy) * float(multiplier)
            scaled[obj.name] = float(data.energy)
        return scaled

    @staticmethod
    def set_emission_strength(multiplier, objects=None):
        """Set Emission Strength on every material whose Emission Color is textured.

        **This controls an appearance, not the lighting.** An emissive map makes a fixture
        read as switched-on; it is not the room's light source, and driving a bake from it
        would tie the illumination to a texture's exposure and give the artist nothing to
        aim or re-color. Real lights come from :meth:`lights_from_geometry` (or from the
        scene's own light objects); this just keeps the glow looking right alongside them.

        Because emission still contributes to a Cycles bake, keep it modest -- push it only
        as far as the fixtures need to *look* correct.

        Parameters:
            multiplier: The Emission Strength to set (not a relative scale).
            objects: Restrict to these objects' materials. ``None`` -> every material.

        Returns:
            Names of the materials touched.
        """
        import bpy

        import pythontk as ptk

        if objects is None:
            materials = list(bpy.data.materials)
        else:
            materials = []
            for obj in ptk.make_iterable(objects):
                obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
                for slot in getattr(obj, "material_slots", []) or []:
                    if slot.material is not None and slot.material not in materials:
                        materials.append(slot.material)

        from blendertk.mat_utils._mat_utils import MatUtils

        touched = []
        for material in materials:
            if MatUtils.get_node_tree(material) is None:
                continue
            for node in material.node_tree.nodes:
                if node.type != "BSDF_PRINCIPLED":
                    continue
                color = node.inputs.get("Emission Color")
                strength = node.inputs.get("Emission Strength")
                if color is not None and color.is_linked and strength is not None:
                    strength.default_value = float(multiplier)
                    if material.name not in touched:
                        touched.append(material.name)
        return touched
