"""blendertk.rig_utils.shadow_rig headless test — projected-shadow rig (driver-based).
Run: blender --background --factory-startup --python blendertk/tests/test_shadow_rig.py

Verifies the rig BUILDS (source/contact/plane/material/silhouette + keyable props incl. the
``opacity`` fade, the measured constants, the canvas and bearing stamps and the target/source
/contact links), the driver chain is wired on the right channels (plane <- contact <- group,
every expression branchless and under the 255-char cap), and it EVALUATES the shared
projection model: the plane's placement, scale, heading and fade equal
``pythontk.ShadowProjection`` at several source positions, a sun (parallel rays, position-
independent) included; the plane covers exactly the targets' projected bounding box; an
overhead source draws the footprint; the anchor slides and the opacity fades as the target
rises; groundHeight moves the plane; an area light's size draws a penumbra. Then the
re-attach paths (from_plane / for_node / planes_for_nodes), Recalculate (live refit vs a baked
plane's kept canvas), set_source, unbake, rebuild, BAKE (keys on the transform AND the fade,
the chain stripped, the Z rotation unrolled, the material following the keyed fade), delete,
export metadata (the v4 record's keys, rounding and meters — mayatk's schema), multi-source,
the lifecycle guards (retired mode alias, create rollback, uniquified re-create, evaluated
footprint, linked-library skip). Then the HORIZON rig (the height-field map is baked and
recorded — size, spans, levels, bounds, height scale, the Blender frame ``b = -Z``, the PNG's
size and its decode; Recalculate re-bakes only on a geometry change; rebuild keeps the type) and PER
OBJECT + ATLAS (one rig per target; packing remaps the quad's UVs into its inset rect, rebinds
the material to the atlas, keeps each plane's own PNG, rewrites one tile in place without
touching the other's bytes; horizon maps pack into their own atlas; unpack restores unit UVs).

Reference geometry: a 2x2x2 cube at the origin -> contact (0, 0, -1), objectHeight 2,
footprintRadius = hypot(2, 2) / 2 = 1.4142, ground 0. A source the tests create stands where they say
(``light_pos``), else above its targets (``ShadowRig.source_position``).
"""

import sys
import os
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def approx(a, b, tol=2e-2):
    return abs(a - b) <= tol


try:
    import math
    import numpy as np
    import bpy
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.rig_utils.shadow_rig import ShadowRig, ShadowPreview
    from pythontk import HeightFieldMap, ShadowAtlas, ShadowProjection
    import pythontk as ptk
    from blendertk.env_utils._env_utils import EnvUtils

    # Every map this suite writes lands in a throwaway project: an unsaved
    # file has no project of its own, and the rig never falls back to temp.
    _workspace_store = ptk.TempArtifacts("btk_shadow_ws", policy="session")
    if not EnvUtils.workspace_root():
        EnvUtils.set_current_workspace(_workspace_store.dir_path())

    # A section's maps go with it: the next one's rig would find a map in the
    # texture folder that no plane reads -- another file's, to it -- and take
    # a ``_<k>`` name (ShadowRig._free_path).
    _maps_dir = ShadowRig.default_texture_dir()
    _maps_before = set(os.listdir(_maps_dir))

    def reset():
        for name in set(os.listdir(_maps_dir)) - _maps_before:
            try:
                os.remove(os.path.join(_maps_dir, name))
            except OSError:
                pass  # a folder, or held open
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for blk in (
            bpy.data.materials,
            bpy.data.images,
            bpy.data.lights,
            bpy.data.actions,
        ):
            for d in list(blk):
                blk.remove(d)

    def cube(name="Cube", loc=(0, 0, 0)):
        # 2x2x2 cube (verts -1..1) via a mesh primitive (no bpy.ops to stay context-clean).
        import bmesh

        me = bpy.data.meshes.new(f"{name}_mesh")
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=2.0)
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        o.location = loc
        bpy.context.collection.objects.link(o)
        return o

    def sun(name="Sun", rot=(math.radians(45), 0.0, 0.0)):
        """A SUN light; rotation X = 45 deg shines toward +Y and down at 45 deg."""
        data = bpy.data.lights.new(name, "SUN")
        o = bpy.data.objects.new(name, data)
        o.rotation_euler = rot
        bpy.context.collection.objects.link(o)
        return o

    def drv(obj, data_path, index):
        ad = getattr(obj, "animation_data", None)
        if not ad:
            return None
        return next(
            (
                d
                for d in ad.drivers
                if d.data_path == data_path
                and (index is None or d.array_index == index)
            ),
            None,
        )

    def all_drivers(rig):
        out = []
        for idb in (rig.shadow_plane, rig.group, rig.contact, rig.material.node_tree):
            ad = getattr(idb, "animation_data", None)
            if ad:
                out.extend(ad.drivers)
        return out

    def action_fcurves(action):
        try:
            fcs = list(action.fcurves)
            if fcs:
                return fcs
        except AttributeError:
            pass
        out = []
        for layer in getattr(action, "layers", []):
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", []):
                    out.extend(bag.fcurves)
        return out

    def ev(o):
        return o.evaluated_get(bpy.context.evaluated_depsgraph_get())

    def post(parent, name="Post"):
        """A tall thin box off to one side of *parent* (a cube reads the same from every
        bearing; this makes the opposite bearing a different silhouette)."""
        import bmesh

        me = bpy.data.meshes.new(f"{name}_mesh")
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(0.6, 0.6, 4.0), verts=bm.verts)
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        o.location = (0.7, -0.7, 1.0)
        bpy.context.collection.objects.link(o)
        o.parent = parent
        return o

    def opacity_value(rig):
        return rig.material.node_tree.nodes["opacity"].outputs[0].default_value

    def cut_fade(plane, value):
        """Break the drive on the plane's preview fade, as by hand, and hold
        *value* there (mirror of mayatk's ``_cut_fade``)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        for mat in plane.data.materials:
            RigUtils.remove_driver(mat.node_tree, ShadowRig._MATERIAL_OPACITY_PATH, None)
            mat.node_tree.nodes["opacity"].outputs[0].default_value = value
        bpy.context.view_layer.update()

    def as_v2_bake(rig):
        """Turn *rig*'s material into a shadows v2 bake's: it follows the
        plane's ``opacity`` (``op``), which the bake keyed with the fade."""
        from blendertk.rig_utils._rig_utils import RigUtils

        nt = rig.material.node_tree
        RigUtils.remove_driver(nt, ShadowRig._MATERIAL_OPACITY_PATH, None)
        fc = nt.driver_add(ShadowRig._MATERIAL_OPACITY_PATH)
        fc.driver.type = "SCRIPTED"
        RigUtils.add_prop_var(fc, "op", rig.shadow_plane, f'["{ShadowRig.OPACITY_ATTR}"]')
        fc.driver.expression = "op"
        RigUtils.refresh_drivers([nt])

    def as_pre_move(rig):
        """Turn *rig* (live) into one built before its fade moved onto the
        material: the material's driver is the bare fade, the plane's
        ``opacity`` mirrors it."""
        from blendertk.rig_utils._rig_utils import RigUtils

        plane, nt = rig.shadow_plane, rig.material.node_tree
        fc = drv(nt, ShadowRig._MATERIAL_OPACITY_PATH, None)
        fc.driver.variables.remove(fc.driver.variables["op"])
        fc.driver.expression = fc.driver.expression[len("op*"):]
        mirror = plane.driver_add(f'["{ShadowRig.OPACITY_ATTR}"]')
        mirror.driver.type = "SCRIPTED"
        RigUtils.add_prop_var(
            mirror, "op", rig.material,
            f"node_tree.{ShadowRig._MATERIAL_OPACITY_PATH}", id_type="MATERIAL",
        )
        mirror.driver.expression = "op"
        RigUtils.refresh_drivers([plane, nt])
        bpy.context.view_layer.update()

    def angle_close(a, b, tol=1e-3):
        d = (a - b + math.pi) % (2 * math.pi) - math.pi
        return abs(d) <= tol

    def ground_lift():
        """The quad's lift over its ground in Blender units: the record's
        ``GROUND_LIFT`` (meters) in the scene's unit."""
        return ptk.ShadowRecord.GROUND_LIFT / ShadowRig.unit_scale()

    def plane_matches_model(plane, label):
        """The drivers' placement equals the pythontk model's for the rig re-attached from
        the plane (the driver chain transcribes the Python)."""
        bpy.context.view_layer.update()
        rig = ShadowRig.from_plane(plane)
        m = rig.current_model()
        (cx, cy), du, dw = m.placement(rig.canvas)
        e = ev(plane)
        loc = e.matrix_world.translation
        ux, uy = m.bearing
        ok_loc = (
            approx(loc.x, cx, 2e-3)
            and approx(loc.y, cy, 2e-3)
            and approx(loc.z, rig.ground_height + ground_lift(), 2e-3)
        )
        ok_scl = approx(e.scale[1], du, 2e-3) and approx(e.scale[0], dw, 2e-3)
        ok_rot = angle_close(e.rotation_euler[2], math.atan2(-ux, uy))
        # The fade: elongation falloff x source-height fade x rise fade.
        contact = rig._contact_point()
        light_z = (
            contact[2] + 1.0
            if ShadowRig.source_is_directional(rig.light)
            else rig.light.matrix_world.translation.z
        )
        p = plane
        stretch = max(1.0, m.length / max(1e-4, 2.0 * rig.footprint_radius))
        expected = float(p["shadowIntensity"]) / max(
            0.001, stretch ** float(p["falloffPower"])
        )
        expected *= min(
            max(
                (light_z - contact[2])
                * ShadowRig.unit_scale()
                / ptk.ShadowRecord.SOURCE_RAMP,
                0.0,
            ),
            1.0,
        )
        expected *= min(
            max(
                1.0
                - max(0.0, contact[2] - rig.ground_height)
                / max(0.001, float(p["fadeHeight"])),
                0.0,
            ),
            1.0,
        )
        expected = min(max(expected, 0.0), 1.0)
        op = float(rig.material.node_tree.nodes["opacity"].outputs[0].default_value)
        ok_op = approx(op, expected, 3e-3)
        check(
            f"{label}: plane placement matches the projection model",
            ok_loc and ok_scl and ok_rot,
            f"loc ({loc.x:.3f},{loc.y:.3f},{loc.z:.3f}) vs ({cx:.3f},{cy:.3f}); "
            f"scale ({e.scale[0]:.3f},{e.scale[1]:.3f}) vs ({dw:.3f},{du:.3f}); "
            f"rz {e.rotation_euler[2]:.3f} vs {math.atan2(-ux, uy):.3f}",
        )
        check(f"{label}: fade matches the model", ok_op, f"{op:.4f} vs {expected:.4f}")
        return m

    def alpha_of(image):
        px = np.empty(len(image.pixels), dtype=np.float32)
        image.pixels.foreach_get(px)
        return px.reshape(image.size[1], image.size[0], 4)[:, :, 3]

    # ======================= SOURCE POSITION =======================
    # A new source stands above what it shadows (2026-11-30): a fixed spot sat under a tall object's top.
    reset()
    tall = cube("Tall", loc=(1.0, 2.0, 1.0))
    bpy.context.view_layer.update()
    sx, sy, sz = ShadowRig.source_position([tall])
    check("a new source stands above its object", sz >= 2.0 + 2.0 - 1e-6, f"{(sx, sy, sz)}")
    rise, run = sz - 2.0, math.hypot(sx - 1.0, sy - 2.0)
    check("at a key light's elevation", 40.0 <= math.degrees(math.atan2(rise, run)) <= 70.0, f"{(sx, sy, sz)}")
    check("nothing casts: the default", tuple(ShadowRig.source_position([])) == ShadowRig.DEFAULT_SOURCE_POSITION)
    # A group's Empty parent measures by its meshes; names resolve (the second review, 2026-11-30).
    group = bpy.data.objects.new("Group", None)
    bpy.context.collection.objects.link(group)
    tall.parent = group
    bpy.context.view_layer.update()
    check("a group measures by its meshes", ShadowRig.source_position([group]) == (sx, sy, sz),
          f"{ShadowRig.source_position([group])} vs {(sx, sy, sz)}")
    check("a name resolves", ShadowRig.source_position(["Tall"]) == (sx, sy, sz))
    made = ShadowRig.ensure_source("placedSource", targets=[tall])
    check("a source made for targets stands above them", abs(made.location.z - sz) < 1e-4, f"{tuple(made.location)}")

    # ============================ BUILD ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    check("default mode is orbit", rig.mode == "orbit", rig.mode)
    check(
        "source empty created",
        rig.light is not None and rig.light.name == "shadow_source",
    )
    check(
        "contact empty parented to target",
        rig.contact is not None and rig.contact.parent is c,
    )
    check(
        "contact sits at footprint min-Z",
        approx(rig.contact.matrix_world.translation[2], -1.0),
        f"z={rig.contact.matrix_world.translation[2]:.3f}",
    )
    check("shadow plane created", rig.shadow_plane is not None)
    check(
        "plane grouped under *_shadow_grp",
        rig.shadow_plane.parent is not None
        and rig.shadow_plane.parent.name.endswith("_shadow_grp"),
    )

    p = rig.shadow_plane
    for prop, val in (
        ("shadowIntensity", 1.0),
        ("falloffPower", 1.2),
        ("maxStretch", ShadowProjection.DEFAULT_MAX_STRETCH),
        ("groundHeight", 0.0),
        ("basePlaneSize", 1.0),
        ("objectHeight", 2.0),
        ("footprintRadius", math.hypot(2, 2) / 2),
        ("fadeHeight", 4.0),
    ):
        check(
            f"plane has {prop}={val:.4g}",
            approx(float(p.get(prop, -99)), val, 1e-3),
            f"{p.get(prop)}",
        )
    check(
        "scaleInfluence is gone (perspective growth is real now)",
        p.get("scaleInfluence") is None,
    )
    check(
        "plane has the opacity fade prop",
        p.get("opacity") is not None,
        f"{p.get('opacity')}",
    )
    expected_bearing = np.array([0, 0, -1]) - np.array([5, 5, 10])
    expected_bearing = expected_bearing / np.linalg.norm(expected_bearing)
    check(
        "silhouette bearing stamped (source -> contact, unit 3D)",
        all(
            approx(float(p.get(k, 9)), v, 1e-3)
            for k, v in zip(ShadowRig._BEARING_PROPS, expected_bearing)
        ),
        f"{[round(float(p.get(k, 9)), 3) for k in ShadowRig._BEARING_PROPS]}",
    )
    canvas = tuple(float(p.get(k, 9)) for k in ShadowRig._CANVAS_PROPS)
    check(
        "canvas fractions stamped",
        canvas[0] < canvas[1] and canvas[2] < canvas[3] and rig.canvas == canvas,
        f"{[round(v, 3) for v in canvas]}",
    )
    targets, source = ShadowRig._rig_links(p)
    check(
        "plane links its targets + source",
        targets == [c] and source is rig.light,
        f"{[t.name for t in targets]} / {getattr(source, 'name', None)}",
    )
    check("plane links its contact", ShadowRig._plane_contact(p) is rig.contact)
    # The contact is named as mayatk's (<base>_contact_loc): one scene's
    # shadows record names one contact from either DCC, and a Unity project
    # keyed to the names finds it (measured 2026-11-08: Box_contact).
    check(
        "the contact is named <base>_contact_loc (mirror of mayatk's)",
        rig.contact.name == "Box_contact_loc",
        rig.contact.name,
    )
    # A rig stamped before the ID pointer finds its contact by name: a .blend
    # saved before the rename names it <base>_contact.
    _pointer = p.pop(ShadowRig._CONTACT_PROP)
    rig.contact.name = "Box_contact"
    check(
        "a rig saved before the rename finds its <base>_contact by name",
        ShadowRig._plane_contact(p) is rig.contact,
    )
    rig.contact.name = "Box_contact_loc"
    check(
        "a rig with no pointer finds its <base>_contact_loc by name",
        ShadowRig._plane_contact(p) is rig.contact,
    )
    p[ShadowRig._CONTACT_PROP] = _pointer

    check(
        "silhouette PNG written",
        bool(rig.texture_path) and os.path.exists(rig.texture_path),
        f"{rig.texture_path}",
    )
    check(
        "an unsaved file's silhouette lands in the workspace's texture folder, "
        "never temp",
        os.path.normcase(os.path.dirname(os.path.normpath(rig.texture_path)))
        == os.path.normcase(os.path.join(EnvUtils.workspace_root(), "sourceimages")),
        f"{rig.texture_path}",
    )
    _pin = EnvUtils.workspace_root()
    EnvUtils.set_current_workspace(None)
    try:
        ShadowRig.default_texture_dir()
        _raised = False
    except ValueError:
        _raised = True
    finally:
        EnvUtils.set_current_workspace(_pin)
    check(
        "an unsaved file with no workspace has nowhere to write maps (no temp)",
        _raised,
    )
    check(
        "image datablock loaded",
        rig.image is not None and tuple(rig.image.size) == (64, 64),
    )
    nt = rig.material.node_tree
    nodes = {n.bl_idname for n in nt.nodes}
    check(
        "material is unlit emission + transparent + mix",
        {
            "ShaderNodeEmission",
            "ShaderNodeBsdfTransparent",
            "ShaderNodeMixShader",
            "ShaderNodeTexImage",
        }
        <= nodes,
        f"{sorted(nodes)}",
    )
    check(
        "plane uses the shadow material",
        len(p.data.materials) == 1 and p.data.materials[0] is rig.material,
    )

    # ---- the driver chain ----
    check(
        "plane location[0]/[1]/[2] driven",
        all(drv(p, "location", i) is not None for i in range(3)),
    )
    check("plane rotation_euler[2] driven", drv(p, "rotation_euler", 2) is not None)
    check(
        "plane scale[0] and scale[1] driven; scale[2] static",
        drv(p, "scale", 0) is not None
        and drv(p, "scale", 1) is not None
        and drv(p, "scale", 2) is None,
    )
    check(
        "group carries the level-1 intermediates",
        all(
            drv(rig.group, f'["{n}"]', None) is not None for n in ShadowRig._GROUP_PROPS
        ),
    )
    check(
        "contact carries the level-2 intermediates",
        all(
            drv(rig.contact, f'["{n}"]', None) is not None
            for n in ShadowRig._CONTACT_PROPS
        ),
    )
    check(
        "opacity math driver on the material node tree",
        drv(nt, ShadowRig._MATERIAL_OPACITY_PATH, None) is not None,
    )
    # The preview fade lives on the material, composed over the plane's
    # authored opacity, which no driver writes (mirror of mayatk's fade node):
    # measured 2026-11-08, a mirror driver shipped the export frame's fade as
    # the plane's static opacity (0.379).
    check(
        "the plane's opacity is authored: no driver writes it",
        drv(p, '["opacity"]', None) is None and approx(float(p["opacity"]), 1.0, 1e-6),
        f"{p.get('opacity')}",
    )
    _drawn = ShadowRig.viewport_fade(p)
    p["opacity"] = 0.5
    p.update_tag()
    bpy.context.view_layer.update()
    check(
        "the material draws the plane's opacity times the preview fade",
        _drawn > 0.05 and approx(ShadowRig.viewport_fade(p), _drawn * 0.5, 1e-4),
        f"{_drawn:.4f} -> {ShadowRig.viewport_fade(p):.4f}",
    )
    p["opacity"] = 1.0
    p.update_tag()
    bpy.context.view_layer.update()
    exprs = [d.driver.expression for d in all_drivers(rig)]
    check(
        "driver expressions are branchless (no ' if '/comparison)",
        all(
            (" if " not in e and "<" not in e and ">" not in e and "==" not in e)
            for e in exprs
        ),
    )
    check(
        "driver expressions fit the 255-char cap",
        all(len(e) <= 255 for e in exprs),
        f"max={max(len(e) for e in exprs)}",
    )
    check(
        "every driver is valid",
        all(d.driver.is_valid for d in all_drivers(rig)),
        f"{[d.data_path for d in all_drivers(rig) if not d.driver.is_valid]}",
    )

    # ============================ EVALUATE vs THE MODEL ============================
    m0 = plane_matches_model(p, "build")
    check(
        "orbit heads away from the light (rz ≈ 2.356, not the mirrored -0.785)",
        angle_close(ev(p).rotation_euler[2], 3 * math.pi / 4),
        f"{ev(p).rotation_euler[2]:.3f}",
    )
    for pos in ((-4, 2, 6), (3, -6, 3), (0.5, 0, 12), (6, 6, 2.5)):
        rig.light.location = pos
        plane_matches_model(p, f"source {pos}")
    rig.light.location = (5, 5, 3)
    low = plane_matches_model(p, "low source")
    check(
        "lowering the source grows the reach",
        low.reach > m0.reach + 1e-3,
        f"{low.reach:.3f} > {m0.reach:.3f}",
    )
    rig.light.location = (5, 5, 10)

    # ---- the plane covers exactly the projected bounding box (at the raster position) ----
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(-6, 2, 5), texture_res=64)
    p = rig.shadow_plane
    bpy.context.view_layer.update()
    corners = np.array(
        [[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=float
    )
    ground, _ = ShadowProjection.project(corners, light=(-6, 2, 5), ground=0.0, up=2)
    model = ShadowRig.from_plane(p).current_model()
    uw = ShadowProjection.to_frame(ground, model)
    mw = ev(p).matrix_world
    world = [
        mw @ __import__("mathutils").Vector((x, y, 0))
        for x in (-0.5, 0.5)
        for y in (-0.5, 0.5)
    ]
    plane_uw = ShadowProjection.to_frame([(v.x, v.y) for v in world], model)
    covers = True
    for axis in (0, 1):
        lo, hi = plane_uw[:, axis].min(), plane_uw[:, axis].max()
        extent = uw[:, axis].max() - uw[:, axis].min()
        covers &= lo <= uw[:, axis].min() + 1e-3 and hi >= uw[:, axis].max() - 1e-3
        covers &= (hi - lo) - extent < 0.12 * max(extent, 1.0) + 1e-3
    check(
        "plane covers the projected bounding box (no wider, no shorter)",
        covers,
        f"plane u {plane_uw[:, 0].min():.3f}..{plane_uw[:, 0].max():.3f} w {plane_uw[:, 1].min():.3f}.."
        f"{plane_uw[:, 1].max():.3f}; shadow u {uw[:, 0].min():.3f}..{uw[:, 0].max():.3f} "
        f"w {uw[:, 1].min():.3f}..{uw[:, 1].max():.3f}",
    )

    # ---- rise: the anchor slides away from the light and the fade drops ----
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    p = rig.shadow_plane
    bpy.context.view_layer.update()
    op_grounded = float(opacity_value(rig))
    c.location = (0, 0, 3)  # contact z = 2
    m = plane_matches_model(p, "risen target")
    check(
        "anchor slides away from the light (k_base = 10/8)",
        approx(m.k_base, 1.25, 1e-3) and approx(m.anchor[0], 5 - 5 * 1.25, 1e-3),
        f"k={m.k_base:.3f} anchor={m.anchor}",
    )
    check(
        "opacity drops with the rise",
        float(opacity_value(rig)) < op_grounded * 0.55,
        f"{float(opacity_value(rig)):.3f} < {op_grounded:.3f} x 0.55",
    )
    c.location = (0, 0, 0)

    # ---- groundHeight is a live prop ----
    p["groundHeight"] = 2.0
    p.update_tag()
    m = plane_matches_model(p, "raised ground")
    check(
        "raised ground: plane sits on it (z = 2 + its lift)",
        approx(ev(p).matrix_world.translation.z, 2.0 + ground_lift(), 1e-5),
    )
    check(
        "raised ground: k_base = 8/11",
        approx(m.k_base, 8 / 11, 1e-3),
        f"{m.k_base:.4f}",
    )
    p["groundHeight"] = 0.0
    p.update_tag()

    # ---- the drivers read the source's WORLD position ----
    holder = bpy.data.objects.new("light_grp", None)
    bpy.context.collection.objects.link(holder)
    rig.light.parent = holder
    holder.location = (5, 0, 0)  # source world x: 5 -> 10
    bpy.context.view_layer.update()
    before_rz = ev(p).rotation_euler[2]
    plane_matches_model(p, "parented source")
    check(
        "moving the source's parent re-heads the shadow",
        not angle_close(ev(p).rotation_euler[2], 3 * math.pi / 4, 0.05),
    )

    # ---- the shadow stays attached to the feet as the source lowers (the reported gap) ----
    reset()
    c = cube("Box", loc=(0, 0, 1))  # resting on the ground
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(6, 0, 20), texture_res=64)
    p = rig.shadow_plane

    def edge_x(local_y):
        # Local -Y is the light-side (near) edge: V = 0 there.
        bpy.context.view_layer.update()
        return (ev(p).matrix_world @ __import__("mathutils").Vector((0, local_y, 0))).x

    near_high = edge_x(-0.5)
    u0 = rig.canvas[0]
    feet = -u0 / (1.0 - u0)  # the anchor's fraction of the canvas
    feet_high = edge_x(-0.5 + feet)
    rig.light.location = (6, 0, 4)
    feet_low = edge_x(-0.5 + feet)
    check(
        "the drawn feet stay under the box's as the source lowers (the anchor keeps "
        "its stamped fraction of the canvas)",
        abs(feet_high) < 0.05 and abs(feet_low) < 0.05 and abs(near_high - 1.0) < 0.2,
        f"feet high {feet_high:.3f} low {feet_low:.3f}; near edge high {near_high:.3f}",
    )
    check(
        "far edge lands where the top's far corner projects (x = -8)",
        abs(edge_x(0.5) + 8.0) < 0.3,
        f"{edge_x(0.5):.3f}",
    )
    check(
        "the canvas's back edge, not the feet, moved to keep them",
        edge_x(-0.5) > near_high + 1.0,
        f"near edge low {edge_x(-0.5):.3f} vs high {near_high:.3f}",
    )
    plane_matches_model(p, "lowered source")

    # ============================ OVERHEAD ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(0, 0, 10), texture_res=64)
    p = rig.shadow_plane
    m = plane_matches_model(p, "overhead")
    e = ev(p)
    check(
        "overhead source: the footprint, centred, square, heading +Y",
        m.overhead
        and approx(e.matrix_world.translation.x, 0, 1e-3)
        and approx(e.matrix_world.translation.y, 0, 1e-3)
        and approx(e.scale[0], e.scale[1], 1e-3)
        and angle_close(e.rotation_euler[2], 0.0),
        f"loc {tuple(round(v, 3) for v in e.matrix_world.translation)} scale {tuple(round(v, 3) for v in e.scale)}",
    )
    check(
        "overhead canvas is the top face's projection (k = 10/9) plus padding",
        2.3 < e.scale[0] < 2.6,
        f"{e.scale[0]:.3f}",
    )
    check(
        "overhead stamp points straight down",
        all(
            approx(float(p[k]), v, 1e-3)
            for k, v in zip(ShadowRig._BEARING_PROPS, (0, 0, -1))
        ),
    )
    check("overhead silhouette is not stale", not ShadowRig.silhouette_is_stale(p))

    # ============================ SOLID MODE ============================
    # The plane rides ptk.ShadowRecord.GROUND_LIFT (0.1 mm) over its ground,
    # the lift every reader shares. Solid mode (Workbench) draws a material by
    # its viewport color, never its map: an opaque quad there hid the floor
    # and z-fought it, a camera 50 m out at the viewport's default clip range
    # (0.01 to 1000 m) streaking up to a quarter of the plane (measured
    # 2026-12-09). Material Preview and a render (EEVEE) still draw the shadow.
    reset()
    import bmesh

    _floor_me = bpy.data.meshes.new("SolidFloor_mesh")
    _bm = bmesh.new()
    bmesh.ops.create_grid(_bm, x_segments=1, y_segments=1, size=200.0)
    _bm.to_mesh(_floor_me)
    _bm.free()
    _floor = bpy.data.objects.new("SolidFloor", _floor_me)
    bpy.context.collection.objects.link(_floor)
    _floor_mat = bpy.data.materials.new("SolidFloor_mat")
    _floor_mat.diffuse_color = (0.8, 0.05, 0.05, 1.0)
    _floor_me.materials.append(_floor_mat)
    _solid_box = cube("SolidBox", loc=(0, 0, 1))
    bpy.context.view_layer.update()
    _solid_rig = ShadowRig.create(
        [_solid_box], light_pos=(6, -4, 12), texture_res=64, ground_height=0.0
    )
    _solid_plane = _solid_rig.shadow_plane
    bpy.context.view_layer.update()
    _scene = bpy.context.scene
    _cam = bpy.data.objects.new("SolidCam", bpy.data.cameras.new("SolidCam"))
    bpy.context.collection.objects.link(_cam)
    _scene.camera = _cam
    _center = _solid_plane.matrix_world.translation.copy()
    _span = max(
        (_solid_plane.matrix_world @ a.co - _solid_plane.matrix_world @ b.co).length
        for a in _solid_plane.data.vertices
        for b in _solid_plane.data.vertices
    )
    _el, _az = math.radians(30.0), math.radians(-60.0)
    _cam.location = _center + type(_center)(
        (
            math.cos(_el) * math.cos(_az) * 50.0,
            math.cos(_el) * math.sin(_az) * 50.0,
            math.sin(_el) * 50.0,
        )
    )
    _cam.rotation_euler = (_center - _cam.location).to_track_quat("-Z", "Y").to_euler()
    _cam.data.clip_start, _cam.data.clip_end = 0.01, 1000.0  # the viewport's defaults
    _cam.data.lens = 36.0 * 50.0 / (1.5 * _span)  # the plane fills two thirds
    _scene.render.resolution_x, _scene.render.resolution_y = 480, 270
    _scene.render.resolution_percentage = 100
    _scene.render.image_settings.file_format = "PNG"
    _scene.view_settings.view_transform = "Standard"
    _solid_dir = os.path.join(_workspace_store.dir_path(), "solid_mode")
    os.makedirs(_solid_dir, exist_ok=True)

    def _render_px(tag):
        path = os.path.join(_solid_dir, tag + ".png")
        _scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(path, check_existing=False)
        px = np.array(img.pixels[:], dtype=np.float32)
        bpy.data.images.remove(img)
        return px.reshape(-1, 4)[:, :3]

    def _plane_changes(engine):
        """Pixels the plane changes, against the same view without it."""
        _scene.render.engine = engine
        with_plane = _render_px(engine + "_plane")
        _solid_plane.hide_render = True
        try:
            bare = _render_px(engine + "_bare")
        finally:
            _solid_plane.hide_render = False
        return int((np.abs(with_plane - bare).max(axis=1) > 0.02).sum())

    _solid_changed = _plane_changes("BLENDER_WORKBENCH")
    check(
        "Solid mode draws a shadow plane clear: no quad over the ground to z-fight it at 50 m",
        _solid_changed == 0,
        f"{_solid_changed} pixels changed",
    )
    _scene.eevee.taa_render_samples = 1
    _eevee_changed = _plane_changes("BLENDER_EEVEE")
    check(
        "EEVEE still draws the shadow the plane carries",
        _eevee_changed > 100,
        f"{_eevee_changed} pixels changed",
    )
    ShadowRig.detach_planes([_solid_plane])
    _detached_changed = _plane_changes("BLENDER_WORKBENCH")
    check(
        "a detached plane, still at the lift, draws clear in Solid mode too",
        _detached_changed == 0,
        f"{_detached_changed} pixels changed",
    )
    _scene.camera = None

    # ============================ SUN ============================
    reset()
    c = cube("Box")
    s = sun()
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], source_name=s.name, texture_res=64)
    p = rig.shadow_plane
    check("a SUN light is a directional source", ShadowRig.source_is_directional(s))
    lz = drv(rig.group, '["sr_Lz"]', None)
    check(
        "sun drivers read the light's matrix_world column",
        lz is not None
        and any(
            v.targets[0].data_path.startswith("matrix_world[")
            for v in lz.driver.variables
        ),
        f"{[v.targets[0].data_path for v in lz.driver.variables] if lz else None}",
    )
    m = plane_matches_model(p, "sun")
    check(
        "sun reach = height x cot(45) = 2", approx(m.reach, 2.0, 1e-2), f"{m.reach:.4f}"
    )
    check(
        "sun bearing = its horizontal direction (+Y)",
        approx(m.bearing[1], 1.0, 1e-3) and approx(m.bearing[0], 0.0, 1e-3),
    )
    before = (
        tuple(ev(p).matrix_world.translation),
        tuple(ev(p).scale),
        ev(p).rotation_euler[2],
    )
    s.location = (8, 3, -2)
    bpy.context.view_layer.update()
    after = (
        tuple(ev(p).matrix_world.translation),
        tuple(ev(p).scale),
        ev(p).rotation_euler[2],
    )
    check(
        "moving the sun changes nothing (parallel rays)",
        all(approx(a, b, 1e-4) for a, b in zip(before[0], after[0]))
        and all(approx(a, b, 1e-4) for a, b in zip(before[1], after[1]))
        and angle_close(before[2], after[2], 1e-4),
    )
    s.rotation_euler = (math.radians(60), 0.0, 0.0)  # 30 deg elevation
    m2 = plane_matches_model(p, "sun at 30 deg elevation")
    check(
        "rotating the sun lower grows the reach (2 x cot 30 = 3.46)",
        approx(m2.reach, 2 / math.tan(math.radians(30)), 1e-2),
        f"{m2.reach:.3f}",
    )

    # ============================ AREA LIGHT PENUMBRA ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    sharp = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    sharp_alpha = alpha_of(sharp.image)
    area_data = bpy.data.lights.new("Area", "AREA")
    area_data.size = 2.0
    area = bpy.data.objects.new("Area", area_data)
    area.location = (5, 5, 10)
    area.scale = (2, 2, 2)
    bpy.context.collection.objects.link(area)
    bpy.context.view_layer.update()
    soft = ShadowRig.create([c], source_name="Area", texture_res=64)
    check(
        "area light size stamped (2 x world scale 2 = 4)",
        approx(float(soft.shadow_plane["sourceSize"]), 4.0, 1e-3),
        f"{soft.shadow_plane.get('sourceSize')}",
    )

    def partial(a):
        return int(((a > 0.05) & (a < 0.95)).sum())

    check(
        "a sized source draws a penumbra (more partial alpha)",
        partial(alpha_of(soft.image)) > partial(sharp_alpha) * 1.3,
        f"{partial(alpha_of(soft.image))} vs {partial(sharp_alpha)}",
    )
    for r in (sharp, soft):
        if r.texture_path and os.path.exists(r.texture_path):
            os.remove(r.texture_path)

    # ============================ RE-ATTACH ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    p = rig.shadow_plane
    again = ShadowRig.from_plane(p)
    check(
        "from_plane resolves targets/source/contact/group/material/image/canvas",
        again is not None
        and again.targets == [c]
        and again.light is rig.light
        and again.contact is rig.contact
        and again.group is rig.group
        and again.material is rig.material
        and again.image is rig.image
        and again.canvas == rig.canvas
        and approx(again.footprint_radius, rig.footprint_radius, 1e-6)
        and again._base == "Box",
    )
    check(
        "the retired _from_plane spelling stays removed (2026-09-21)",
        not hasattr(ShadowRig, "_from_plane"),
    )
    for label, node in (
        ("plane", p),
        ("group", rig.group),
        ("target", c),
        ("source", rig.light),
        ("contact", rig.contact),
    ):
        found = ShadowRig.for_node(node)
        check(
            f"for_node resolves the rig from its {label}",
            found is not None and found.shadow_plane is p,
        )
    other = cube("Other", loc=(9, 9, 0))
    check("for_node ignores an unrelated object", ShadowRig.for_node(other) is None)
    check(
        "planes_for_nodes dedups target + source",
        len(ShadowRig.planes_for_nodes([c, rig.light])) == 1,
    )
    check("for_nodes lists distinct rigs", len(ShadowRig.for_nodes([c, other])) == 1)
    check(
        "find_shadow_planes on a target alone finds nothing (planes_for_nodes follows the links)",
        ShadowRig.find_shadow_planes([c]) == []
        and ShadowRig.planes_for_nodes([c]) == [p],
    )

    # The record is export-scoped (mirror of mayatk's): a plane outside the
    # export set would ship its silhouette with nothing to bind it to; an
    # empty scope ships none (find_shadow_planes reads it as the file).
    def _scoped_planes(scope):
        rec = ShadowRig.export_record(ptk.ExportContext(scope=scope))
        return [pl["name"] for pl in rec.payload["planes"]] if rec else []

    check(
        "a scoped export names only the export set's planes",
        _scoped_planes((p.name,)) == [p.name]
        and _scoped_planes((other.name,)) == []
        and _scoped_planes(()) == []
        and _scoped_planes(None) == [p.name],
        (
            _scoped_planes((p.name,)),
            _scoped_planes((other.name,)),
            _scoped_planes(None),
        ),
    )

    # ============================ RECALCULATE ============================
    reset()
    c = cube("Box")
    post(c)
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    p = rig.shadow_plane
    path = rig.texture_path
    canvas0 = rig.canvas
    before_png = open(path, "rb").read()
    check("fresh silhouette is not stale", not ShadowRig.silhouette_is_stale(p))
    rig.light.location = (-5, -5, 10)
    bpy.context.view_layer.update()
    check("moved source marks the silhouette stale", ShadowRig.silhouette_is_stale(p))
    check(
        "refresh re-rasterizes the live rig", ShadowRig.refresh_silhouette([p]) == [p]
    )
    check("refresh clears the stale flag", not ShadowRig.silhouette_is_stale(p))
    refit = tuple(float(p[k]) for k in ShadowRig._CANVAS_PROPS)
    check(
        "live refresh refits the canvas",
        refit != canvas0,
        f"{[round(v, 3) for v in refit]}",
    )
    plane_matches_model(p, "after refit")
    check(
        "refresh rewrites the PNG in place",
        open(path, "rb").read() != before_png
        and ShadowRig._plane_texture_path(p) == path,
    )
    rig.light.location = (5, 5, 10)
    bpy.context.view_layer.update()
    rig.bake(1, 2)
    check(
        "baked rig reports the moved-back source stale",
        ShadowRig.silhouette_is_stale(p),
    )
    check("refresh works on a baked rig", ShadowRig.refresh_silhouette([p]) == [p])
    check(
        "baked refresh keeps the canvas stamps (the keys own the placement)",
        tuple(float(p[k]) for k in ShadowRig._CANVAS_PROPS) == refit,
    )
    check(
        "baked refresh restamps the bearing",
        approx(float(p["silhouetteBearingX"]), -5 / math.sqrt(25 + 25 + 121), 1e-3)
        and not ShadowRig.silhouette_is_stale(p),
    )
    if os.path.exists(path):
        os.remove(path)

    # ---- unstamped rig ----
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    del rig.shadow_plane[ShadowRig._TARGETS_PROP]
    check(
        "refresh skips an unstamped rig",
        ShadowRig.refresh_silhouette([rig.shadow_plane]) == [],
    )
    check(
        "unstamped rig is never stale",
        not ShadowRig.silhouette_is_stale(rig.shadow_plane),
    )
    check(
        "for_node finds nothing on an unstamped plane",
        ShadowRig.for_node(rig.shadow_plane) is None,
    )

    # ============================ SET SOURCE / UNBAKE / REBUILD ============================
    reset()
    c = cube("Box")
    s = sun(rot=(math.radians(60), 0.0, math.radians(20)))
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    p = rig.shadow_plane
    rig.set_source(s.name, size=64)
    check("set_source relinks the source", ShadowRig._rig_links(p)[1] is s)
    lz = drv(rig.group, '["sr_Lz"]', None)
    check(
        "set_source rebuilt the chain for a sun",
        lz is not None
        and any(
            v.targets[0].data_path.startswith("matrix_world[")
            for v in lz.driver.variables
        ),
    )
    plane_matches_model(p, "after set_source")

    rig.bake(1, 3)
    check(
        "baked plane is baked, not live",
        ShadowRig.plane_is_baked(p) and not ShadowRig.plane_is_live(p),
    )
    check(
        "bake strips the chain on group + contact; the material holds the fade",
        drv(rig.group, '["sr_kb"]', None) is None
        and drv(rig.contact, '["sr_len"]', None) is None
        and drv(rig.material.node_tree, ShadowRig._MATERIAL_OPACITY_PATH, None)
        is not None
        and drv(
            rig.material.node_tree, ShadowRig._MATERIAL_OPACITY_PATH, None
        ).driver.expression
        == "op*min(max(i,0),1)",
    )
    check("unbake restores the drivers", ShadowRig.unbake_planes([p]) == [p])
    check(
        "unbaked plane is live, not baked",
        ShadowRig.plane_is_live(p) and not ShadowRig.plane_is_baked(p),
    )
    bpy.context.view_layer.update()
    rz0 = ev(p).rotation_euler[2]
    s.rotation_euler = (math.radians(60), 0.0, math.radians(120))
    plane_matches_model(p, "after unbake")
    check(
        "unbaked plane follows the source again",
        not angle_close(ev(p).rotation_euler[2], rz0, 0.05),
    )
    check("a second unbake finds nothing baked", ShadowRig.unbake_planes([p]) == [])
    rig.bake(1, 3)
    rig.set_source("shadow_source", size=64)
    check(
        "set_source on a baked plane restores the drivers", ShadowRig.plane_is_live(p)
    )
    plane_matches_model(p, "re-sourced after bake")

    c.scale = (1, 1, 2)  # 4 tall
    bpy.context.view_layer.update()
    tex_before = rig.texture_path
    new = ShadowRig.rebuild(p, texture_res=32)
    check(
        "rebuild keeps the plane name and reads the new geometry",
        new is not None
        and new.shadow_plane.name == "Box_shadow"
        and bpy.data.objects.get("Box1_shadow") is None
        and approx(float(new.shadow_plane["objectHeight"]), 4.0, 1e-3)
        and tuple(new.image.size) == (32, 32)
        and ShadowRig._rig_links(new.shadow_plane)[1]
        is bpy.data.objects.get("shadow_source")
        and len(ShadowRig.find_shadow_planes()) == 1,
        f"{getattr(getattr(new, 'shadow_plane', None), 'name', None)} h={new.shadow_plane.get('objectHeight') if new else None}",
    )
    # Each Rebuild wrote Box_shadow_1.png, _2... beside the old map and left it.
    folder = os.path.dirname(tex_before) if tex_before else ""
    check(
        "rebuild keeps its map's name and leaves no old map beside it",
        new is not None
        and os.path.normcase(new.texture_path or "") == os.path.normcase(tex_before or "")
        and sorted(f for f in os.listdir(folder) if f.startswith("Box_shadow"))
        == ["Box_shadow.png"],
        f"{tex_before} -> {getattr(new, 'texture_path', None)}; "
        f"{sorted(f for f in os.listdir(folder) if f.startswith('Box_shadow')) if folder else None}",
    )
    for t in (tex_before, new.texture_path if new else None):
        if t and os.path.exists(t):
            os.remove(t)

    # ============================ BAKE ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    p = rig.shadow_plane
    p["shadowIntensity"] = 0.7
    p.update_tag()
    bpy.context.view_layer.update()
    driven = (tuple(ev(p).matrix_world.translation), float(opacity_value(rig)))
    # A raise mid-walk left the scene on the frame it was sampling: the walk set the frame
    # back only when it ended.
    from blendertk.core_utils._core_utils import CoreUtils as _CU

    _prior = bpy.context.scene.frame_current
    bpy.context.scene.frame_set(7)
    _own = _CU.__dict__.get("_evaluated_depsgraph")
    _real = _CU._evaluated_depsgraph
    _seen = []

    def _depsgraph_then_fail(*a, **k):
        _seen.append(bpy.context.scene.frame_current)
        if bpy.context.scene.frame_current == 2:  # the walk runs 1..3 from 7
            raise RuntimeError("mid-walk")
        return _real(*a, **k)

    _CU._evaluated_depsgraph = staticmethod(_depsgraph_then_fail)
    try:
        rig.bake(1, 3)
        _raised = False
    except RuntimeError:
        _raised = True
    finally:
        if _own is None:
            del _CU._evaluated_depsgraph
        else:
            _CU._evaluated_depsgraph = _own
    check(
        "bake: a raise mid-walk puts the frame back, the drivers kept",
        _raised
        and bpy.context.scene.frame_current == 7
        and bool(p.animation_data and p.animation_data.drivers),
        f"raised {_raised}, frame {bpy.context.scene.frame_current}, walked {_seen}",
    )
    bpy.context.scene.frame_set(_prior)
    baked = rig.bake(1, 3)
    check("bake returns the plane", baked == [p])
    check(
        "bake strips the plane's drivers",
        not (p.animation_data and p.animation_data.drivers),
    )
    fcs = action_fcurves(p.animation_data.action)
    paths = {(f.data_path, f.array_index) for f in fcs}
    check(
        "bake keys location/rotation/scale",
        {("location", 0), ("rotation_euler", 2), ("scale", 1)} <= paths,
        f"{sorted(paths)}",
    )
    # shadows v3 (2026-11-07): every reader evaluates the fade from the record
    # (ptk.ShadowProjection.fade), so a bake keys none -- the plane takes no part
    # in the render_effects record -- and holds the viewport fade at its intensity.
    check(
        "bake keys no fade",
        not any(path == '["opacity"]' for path, _ in paths),
        f"{sorted(paths)}",
    )
    loc_fc = next(f for f in fcs if f.data_path == "location" and f.array_index == 0)
    check("baked keys span the range (3 keys)", len(loc_fc.keyframe_points) == 3)
    bpy.context.scene.frame_set(2)
    bpy.context.view_layer.update()
    check(
        "baked values match the driven ones; the fade holds at the intensity",
        approx(ev(p).matrix_world.translation.x, driven[0][0], 1e-3)
        and approx(ShadowRig.viewport_fade(p), 0.7, 1e-6)
        and approx(float(p["opacity"]), 1.0, 1e-6),
        f"{ev(p).matrix_world.translation.x:.4f} vs {driven[0][0]:.4f}; "
        f"{ShadowRig.viewport_fade(p):.4f} vs 0.7; opacity {float(p['opacity']):.4f}",
    )
    p["opacity"] = 0.5
    p.update_tag()
    bpy.context.view_layer.update()
    check(
        "a baked plane's held fade still composes over its authored opacity",
        approx(ShadowRig.viewport_fade(p), 0.35, 1e-6),
        f"{ShadowRig.viewport_fade(p):.4f}",
    )
    p["opacity"] = 1.0
    p.update_tag()
    bpy.context.view_layer.update()
    check("second bake is a no-op", ShadowRig.bake_planes([p]) == [])
    bpy.context.scene.frame_set(1)

    # ---- a v2 bake's fade keys are retired at export ----
    # Bug: a plane baked under shadows v2 kept its keyed ["opacity"] -- a bake
    # skips a baked plane, and only Set Source and Unbake cleared it -- so its
    # export still shipped its fade in render_effects, and every v3 reader,
    # which evaluates the fade itself, faded it twice. An export strips the
    # keys before any record is produced, holds the fade at the intensity, and
    # says so once. Added: 2026-11-07.
    from blendertk.env_utils.fbx_utils import FbxUtils
    from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

    as_v2_bake(rig)
    for f, v in ((1, 0.6), (2, 0.0), (3, 0.4)):
        p[ShadowRig.OPACITY_ATTR] = v
        p.keyframe_insert(f'["{ShadowRig.OPACITY_ATTR}"]', frame=f)
    _v2_keyed = p.name in [c["target"] for c in RenderEffects.effect_curves().get("curves", ())]
    with FbxUtils.export_prepared(FbxUtils.export_context()) as _v2_snap:
        _v2_fx = _v2_snap.produced.get("render_effects")
    _v2_nodes = [c["target"] for c in (_v2_fx.payload.get("curves", []) if _v2_fx else [])]
    _v2_left = [
        f for f in action_fcurves(p.animation_data.action) if f.data_path == '["opacity"]'
    ]
    _v2_told = [n for n in _v2_snap.noted.get("shadows", []) if p.name in n]
    check(
        "an export retires a v2 bake's fade keys: no render_effects curve, held, told once",
        _v2_keyed
        and p.name not in _v2_nodes
        and not _v2_left
        and approx(float(p[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6)
        and approx(ShadowRig.viewport_fade(p), 0.7, 1e-6)
        and len(_v2_told) == 1,
        f"keyed {_v2_keyed}, {_v2_nodes}, {len(_v2_left)} curve(s), "
        f"{float(p[ShadowRig.OPACITY_ATTR]):.3f}, {ShadowRig.viewport_fade(p):.3f}, "
        f"{_v2_snap.noted}",
    )
    with FbxUtils.export_prepared(FbxUtils.export_context()) as _v2_again:
        pass
    check(
        "...and the next export says nothing of it",
        not [n for n in _v2_again.noted.get("shadows", []) if p.name in n],
        f"{_v2_again.noted}",
    )

    # ---- a failed re-bake and a left-out plane are told once ----
    # Bug: an export that could not re-bake a plane's existing map shipped the
    # old one in silence, and a plane left out with no map was only logged, on
    # every authoring publish. Both go through the export's report, once a
    # session per plane. Added: 2026-11-07.
    bpy.data.objects.remove(c, do_unlink=True)  # no target to re-bake from
    _n1, _n2 = ptk.ExportContext(), ptk.ExportContext()
    _kept = ShadowRig.export_record(_n1)
    ShadowRig.export_record(_n2)
    _told = [n for n in _n1.notes if "re-baked" in n]
    check(
        "a failed re-bake of a plane's map is told once",
        _kept is not None
        and len(_told) == 1
        and p.name in _told[0]
        and not [n for n in _n2.notes if "re-baked" in n],
        f"{_n1.notes} / {_n2.notes}",
    )
    os.remove(ShadowRig._plane_horizon_path(p))
    p[ShadowRig._HORIZON_TEX_PROP] = ""
    _n1, _n2 = ptk.ExportContext(), ptk.ExportContext()
    _gone = ShadowRig.export_record(_n1) is None and ShadowRig.export_record(_n2) is None
    check(
        "a plane left out with no map is told once",
        _gone
        and len([n for n in _n1.notes if "no horizon map" in n]) == 1
        and not [n for n in _n2.notes if "no horizon map" in n],
        f"{_n1.notes} / {_n2.notes}",
    )
    # Bug: the bake's error was dropped, and the note guessed the cause.
    # Fixed: 2026-12-03
    check(
        "the left-out note carries the bake's own error",
        any("none could be baked: its targets are gone" in n for n in _n1.notes),
        f"{_n1.notes}",
    )

    # ---- detach bakes a baked plane's fade where it stands ----
    # Bug: a bake holds the plane's opacity at its intensity, so detaching a
    # baked plane multiplied the intensity into its PNG, not the fade it
    # draws. Added: 2026-11-07.
    bpy.context.view_layer.update()
    _want = ptk.ShadowRecord.fade(
        ShadowRig.plane_record(p),
        ShadowRig.unit_scale(),
        tuple(rig.contact.matrix_world.translation),
        tuple(rig.light.matrix_world.translation),
        up=2,
    )
    _peak = int(ShadowRig._read_png(ShadowRig._plane_texture_path(p))[..., 3].max())
    _path = ShadowRig.detach_planes([p]).get(p.name, "")
    _got = int(ShadowRig._read_png(_path)[..., 3].max()) if os.path.isfile(_path) else -1
    check(
        "detach bakes a baked plane's fade, not its held intensity",
        _want < 0.65 and abs(_got - round(_peak * _want)) <= 1,
        f"fade {_want:.3f}: peak {_peak} -> {_got}",
    )
    check("second bake is a no-op", ShadowRig.bake_planes([p]) == [])
    bpy.context.scene.frame_set(1)

    # ---- the live fade is the shared model's (shadows v4) ----
    # The material's driven fade (the viewport preview) equals
    # ptk.ShadowRecord.fade over the record (meters) at every frame within
    # 1e-6 -- a point source dropping under the contact through the ramp
    # (ShadowRecord.SOURCE_RAMP, one centimeter) over a rising target, and a
    # sun crossing the horizon. Bug: the sun's drivers used the
    # parallel-projection forms (k = 1) where the record states the far
    # point, 3.4e-6 off at a grazing sun. Fixed: 2026-11-07. The preview
    # ramped over one Blender unit where the record states a centimeter.
    # Fixed: 2026-12-05.
    for kind in ("point", "sun"):
        reset()
        c = cube("Box", loc=(0, 0, 1))
        bpy.context.view_layer.update()
        if kind == "point":
            rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
            # Frame 20 holds the source inside the ramp, half a centimeter
            # over the contact (the box's underside, on the ground).
            for f, pos in (
                (1, (5, 5, 10)),
                (20, (3, 5, 0.005)),
                (40, (2, 5, 0.0)),
                (60, (-2, -3, 6)),
            ):
                rig.light.location = pos
                rig.light.keyframe_insert("location", frame=f)
        else:
            s = sun("FadeSun", rot=(math.radians(45), 0.0, math.radians(20)))
            for f, r in ((1, (45, 0, 20)), (30, (87, 0, 90)), (40, (95, 0, 120))):
                s.rotation_euler = tuple(math.radians(v) for v in r)
                s.keyframe_insert("rotation_euler", frame=f)
            rig = ShadowRig.create([c], source_name=s.name, texture_res=32)
        for f, z in ((1, 1), (30, 1), (45, 3.5), (60, 1)):
            c.location[2] = z
            c.keyframe_insert("location", index=2, frame=f)
        p = rig.shadow_plane
        p["shadowIntensity"], p["falloffPower"], p["fadeHeight"] = 0.8, 1.7, 3.0
        p.update_tag()
        rec = ShadowRig.plane_record(p)
        unit = ShadowRig.unit_scale()
        worst, branches = 0.0, set()
        for f in range(1, 61):
            bpy.context.scene.frame_set(f - 1)
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            C = np.array(rig.contact.evaluated_get(dg).matrix_world.translation)
            Lm = rig.light.evaluated_get(dg).matrix_world
            if kind == "sun":
                d = -np.array([Lm[0][2], Lm[1][2], Lm[2][2]])
                model = ptk.ShadowRecord.fade(
                    rec, unit, C, None, direction=d / np.linalg.norm(d), up=2
                )
            else:
                L = np.array(Lm.translation)
                model = ptk.ShadowRecord.fade(rec, unit, C, L, up=2)
                if 0.0 < (L[2] - C[2]) * unit < rec["source_ramp"]:
                    branches.add("ramp")
            if C[2] > 0.0:
                branches.add("rising")
            live = float(
                rig.material.evaluated_get(dg).node_tree.nodes["opacity"].outputs[0].default_value
            )
            worst = max(worst, abs(live - model))
        check(
            f"the live fade is ShadowProjection.fade's at every frame ({kind})",
            worst < 1e-6 and "rising" in branches and (kind == "sun" or "ramp" in branches),
            f"worst {worst:.2e}, {sorted(branches)}",
        )
        bpy.context.scene.frame_set(1)

    # ---- rotation unroll: source crossing behind the target ----
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(2, 5, 10), texture_res=32)
    L = rig.light
    L.location = (2, 5, 10)
    L.keyframe_insert("location", frame=1)
    L.location = (-2, 5, 10)
    L.keyframe_insert("location", frame=3)
    rig.bake(1, 3)
    fcs = action_fcurves(rig.shadow_plane.animation_data.action)
    rot_fc = next(
        (f for f in fcs if f.data_path == "rotation_euler" and f.array_index == 2), None
    )
    vals = [kp.co[1] for kp in rot_fc.keyframe_points] if rot_fc else []
    jumps = [abs(b - a) for a, b in zip(vals, vals[1:])]
    check(
        "baked Z rotation is unrolled (no ±pi jump between frames)",
        bool(jumps) and max(jumps) < math.pi / 2,
        f"{[round(v, 3) for v in vals]}",
    )

    # ---- batch bake ----
    reset()
    c = cube("Box")
    c2 = cube("Box2", loc=(6, 0, 0))
    bpy.context.view_layer.update()
    r1 = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    r2 = ShadowRig.create([c2], light_pos=(5, 5, 10), texture_res=32)
    baked = ShadowRig.bake_planes()
    check(
        "bake_planes(None) bakes every live rig",
        sorted(o.name for o in baked)
        == sorted([r1.shadow_plane.name, r2.shadow_plane.name]),
    )

    # ============================ EXPORT METADATA ============================
    import json as _json
    from blendertk.node_utils.data_nodes import DataNodes

    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    p = rig.shadow_plane
    raw = ptk.SceneRecords.SHADOWS.read_text(DataNodes)
    payload = _json.loads(raw) if raw else {}
    recs = {r["name"]: r for r in payload.get("planes", [])}
    check(
        "the shadows record published on the data_export carrier",
        payload.get("version") == ptk.SceneRecords.SHADOWS.version and p.name in recs,
        f"{raw}",
    )
    check(
        "record carries the silhouette filename",
        recs.get(p.name, {}).get("silhouette", {}).get("texture") == "Box_shadow.png",
        f"{recs.get(p.name)}",
    )
    check(
        "record carries the authored intensity",
        approx(recs.get(p.name, {}).get("intensity", -1), 1.0),
    )
    # v4: the engine's runtime inputs ride the record (the contract in
    # pythontk/docs/reference/formats/shadow_planes.md), every length in meters -- the same
    # keys and rounding mayatk writes.
    check(
        "payload states its lengths in meters: no unit_scale",
        "unit_scale" not in payload,
        f"{sorted(payload)}",
    )
    rec = recs.get(p.name, {})
    check(
        "record: a projected rig draws its silhouette (no type field)",
        "type" not in rec and rec.get("silhouette", {}).get("draw") is True,
        f"{rec.get('silhouette')}",
    )
    check(
        "record: the fade's terms",
        approx(rec.get("falloff_power", -1), 1.2, 1e-9)
        and approx(rec.get("fade_height", -1), 4.0, 1e-3),
        f"{rec.get('falloff_power')} / {rec.get('fade_height')}",
    )
    check(
        "record: a projected rig carries its horizon map",
        rec.get("horizon", {}).get("texture") == "Box_horizon.png",
        f"{rec.get('horizon')}",
    )
    check(
        "record: the declared shape",
        ptk.ShadowRecord.validate(payload).errors == [],
        f"{ptk.ShadowRecord.validate(payload).errors}",
    )
    # Every plane carries its map: one with none (a rig built before every rig
    # baked one) has it baked by the producer. Added: 2026-11-07.
    _hz = ShadowRig._plane_horizon_path(p)
    os.remove(_hz)
    p[ShadowRig._HORIZON_TEX_PROP] = ""
    _missing = "horizon" not in ShadowRig.plane_record(p)
    _rebaked = ShadowRig.export_record(ptk.ExportContext()).payload["planes"][0]
    check(
        "an export bakes the horizon map a plane lacks",
        _missing
        and _rebaked.get("horizon", {}).get("texture") == "Box_horizon.png"
        and os.path.exists(_hz),
        f"{_rebaked.get('horizon')}",
    )
    check(
        "record: source + source_type",
        rec.get("source") == ShadowRig.DEFAULT_SOURCE_NAME
        and rec.get("source_type") == "point",
        f"{rec.get('source')} / {rec.get('source_type')}",
    )
    check(
        "record: follow_source on",
        rec.get("follow_source") is True,
        f"{rec.get('follow_source')}",
    )
    check(
        "record: contact leaf name",
        rec.get("contact") == "Box_contact_loc",
        f"{rec.get('contact')}",
    )
    check(
        "record: model inputs",
        approx(rec.get("radius", -1), math.hypot(2, 2) / 2, 1e-3)
        and approx(rec.get("height", -1), 2.0, 1e-3)
        and approx(rec.get("max_stretch", -1), 6.0, 1e-3)
        and approx(rec.get("ground", -1), 0.0, 1e-9)
        and len(rec.get("canvas", [])) == 4
        and "canvas" not in rec.get("silhouette", {})
        and rec.get("source_ramp") == ptk.ShadowRecord.SOURCE_RAMP,
        f"{ {k: rec.get(k) for k in ('radius', 'height', 'max_stretch', 'ground', 'source_ramp')} }",
    )
    check(
        "record: no atlas on an unpacked rig",
        "atlas" not in rec.get("silhouette", {}),
        f"{sorted(rec)}",
    )
    check(
        "record key set matches mayatk's v3 schema",
        sorted(rec)
        == sorted(
            [
                "name",
                "intensity",
                "source",
                "source_type",
                "source_size",
                "source_angle",
                "follow_source",
                "contact",
                "ground",
                "radius",
                "height",
                "max_stretch",
                "falloff_power",
                "fade_height",
                "source_ramp",
                "canvas",
                "horizon",
                "silhouette",
            ]
        ),
        f"{sorted(rec)}",
    )
    # A SUN source records its angular diameter instead of a world size.
    reset()
    c = cube("Box")
    sun("Sun")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], source_name="Sun", texture_res=32)
    rec = ptk.SceneRecords.SHADOWS.load(DataNodes)["planes"][0]
    check(
        "record: a sun is directional and carries source_angle",
        rec["source_type"] == "directional"
        and rec["source_size"] == 0.0
        and rec["source_angle"] > 0.0,
        f"{rec['source_type']} {rec['source_angle']}",
    )

    # ---- shadows v4: a centimeter scene's record states meters ----
    # Bug: v3 wrote every length in Blender units beside a unit_scale, and
    # the source ramp as one of those units (1 m at scale_length 1, 1 cm at
    # 0.01) where Maya's rig ramped over 1 cm. The record is in the frame
    # now: each length a Blender unit times scale_length, the ramp
    # ShadowRecord.SOURCE_RAMP, the quad lifted GROUND_LIFT over its ground
    # in the scene's units. Added: 2026-12-05.
    _units = bpy.context.scene.unit_settings
    _was = (_units.system, _units.scale_length)
    _per_scale = {}
    try:
        for _scale in (1.0, 0.01):
            reset()
            _units.system, _units.scale_length = "METRIC", _scale
            c = cube("UnitBox", loc=(0, 0, 1.5))  # standing on the ground
            bpy.context.view_layer.update()
            rig = ShadowRig.create(
                [c], light_pos=(5, 5, 10), texture_res=32, ground_height=0.5
            )
            bpy.context.view_layer.update()
            _rec = ShadowRig.export_record(ptk.ExportContext()).payload
            _per_scale[_scale] = (
                _rec,
                ev(rig.shadow_plane).matrix_world.translation.z,
                ShadowRig.plane_fade(rig.shadow_plane),
                ShadowRig.viewport_fade(rig.shadow_plane),
            )
    finally:
        _units.system, _units.scale_length = _was
    _m, _cm = _per_scale.get(1.0), _per_scale.get(0.01)
    _lengths = ("ground", "radius", "height", "fade_height", "source_size")
    _m_plane = (_m[0]["planes"] or [{}])[0] if _m else {}
    _cm_plane = (_cm[0]["planes"] or [{}])[0] if _cm else {}
    check(
        "shadows v4: a centimeter scene states each length in meters",
        bool(_m_plane and _cm_plane)
        and "unit_scale" not in _cm[0]
        and all(
            approx(_cm_plane[k], _m_plane[k] * 0.01, 2e-6) for k in _lengths
        )
        and all(
            approx(a, b * 0.01, 2e-6)
            for a, b in zip(
                _cm_plane["horizon"]["bounds"], _m_plane["horizon"]["bounds"]
            )
        )
        and approx(
            _cm_plane["horizon"]["height_scale"],
            _m_plane["horizon"]["height_scale"] * 0.01,
            2e-6,
        )
        and approx(_m_plane["ground"], 0.5, 1e-9)
        and approx(_cm_plane["ground"], 0.005, 1e-9),
        f"{ {k: (_m_plane.get(k), _cm_plane.get(k)) for k in _lengths} }",
    )
    check(
        "...its source ramp one centimeter whatever the unit",
        _m_plane.get("source_ramp") == ptk.ShadowRecord.SOURCE_RAMP
        and _cm_plane.get("source_ramp") == ptk.ShadowRecord.SOURCE_RAMP,
        f"{_m_plane.get('source_ramp')} / {_cm_plane.get('source_ramp')}",
    )
    check(
        "...and its quad lifted GROUND_LIFT over its ground, in the scene's units",
        bool(_m and _cm)
        and approx(_m[1], 0.5 + ptk.ShadowRecord.GROUND_LIFT, 1e-6)
        and approx(_cm[1], 0.5 + ptk.ShadowRecord.GROUND_LIFT / 0.01, 1e-6),
        f"{_m and _m[1]} / {_cm and _cm[1]}",
    )
    # Bug: at one unit a meter, a ground at 0 left the quad on it: the lift's
    # driver, worth GROUND_LIFT (0.0001), read as the 0 of the identity key
    # Blender 5.1's driver_add maps a driver through (BlenderShadowPlaneMeters'
    # delivery). Added: 2026-12-05.
    reset()
    _units.system, _units.scale_length = "METRIC", 1.0
    try:
        c = cube("FloorBox", loc=(0, 0, 1.0))
        bpy.context.view_layer.update()
        rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
        bpy.context.view_layer.update()
        _z = ev(rig.shadow_plane).matrix_world.translation.z
        _baked = ShadowRig.bake_planes([rig.shadow_plane])
        _keys = {
            round(k.co[1], 9)
            for fc in action_fcurves(rig.shadow_plane.animation_data.action)
            if fc.data_path == "location" and fc.array_index == 2
            for k in fc.keyframe_points
        } if _baked else set()
    finally:
        _units.system, _units.scale_length = _was
    check(
        "...a meter scene's quad, its ground at 0, lifted GROUND_LIFT, and baked so",
        approx(_z, ptk.ShadowRecord.GROUND_LIFT, 1e-9)
        and _keys == {round(ptk.ShadowRecord.GROUND_LIFT, 9)},
        f"z {_z}, baked z {_keys}",
    )
    check(
        "...and the fade the viewport draws is the record's, at either unit",
        bool(_m and _cm)
        and approx(_m[2], _m[3], 1e-5)
        and approx(_cm[2], _cm[3], 1e-5),
        f"{_m and _m[2:]} / {_cm and _cm[2:]}",
    )

    # ============================ MULTI-SOURCE ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rigs = ShadowRig.create_for_sources(
        [c], ["shadow_source", "fillLight"], texture_res=32
    )
    check(
        "create_for_sources builds one plane per source, default keeps the plain name",
        [r.shadow_plane.name for r in rigs] == ["Box_shadow", "Box_fillLight_shadow"],
        f"{[r.shadow_plane.name for r in rigs]}",
    )
    check("per-source PNGs are distinct", rigs[0].texture_path != rigs[1].texture_path)
    check(
        "an existing object is a valid source (no extra empty)",
        bpy.data.objects.get("fillLight") is rigs[1].light,
    )
    for r in rigs:
        if r.texture_path and os.path.exists(r.texture_path):
            os.remove(r.texture_path)

    # ============================ RE-ENTRANCY + GUARDS ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    p = rig.shadow_plane
    rig2 = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    n_first = len(
        [
            d
            for d in p.animation_data.drivers
            if d.data_path == "location" and d.array_index == 0
        ]
    )
    check(
        "re-create does not stack drivers on the first rig", n_first == 1, f"{n_first}"
    )
    check(
        "re-create uniquifies the second rig (Maya parity)",
        rig2.shadow_plane.name == "Box1_shadow"
        and rig2.material is not rig.material
        and os.path.basename(rig2.texture_path) == "Box1_shadow.png",
        f"{rig2.shadow_plane.name} / {rig2.material.name} / {rig2.texture_path}",
    )
    check(
        "first rig keeps its own opacity driver",
        drv(rig.material.node_tree, ShadowRig._MATERIAL_OPACITY_PATH, None) is not None,
    )
    for extra_tex in (rig.texture_path, rig2.texture_path):
        if extra_tex and os.path.exists(extra_tex):
            os.remove(extra_tex)

    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32, mode="stretch")
    check(
        "the retired 'stretch' mode builds as orbit, with no alias table left",
        rig.mode == "orbit" and not hasattr(ShadowRig, "_DEPRECATED_MODES"),
    )

    # ---- create rollback ----
    reset()
    holder = bpy.data.objects.new("NoMesh", None)  # empty, no mesh descendants
    bpy.context.collection.objects.link(holder)
    bpy.context.view_layer.update()
    before = {
        "objects": {o.name for o in bpy.data.objects},
        "meshes": {m.name for m in bpy.data.meshes},
        "materials": {m.name for m in bpy.data.materials},
        "images": {i.name for i in bpy.data.images},
    }
    try:
        ShadowRig.create([holder], texture_res=32)
        check("mesh-less target raises", False)
    except ValueError:
        check("mesh-less target raises", True)
    after = {
        "objects": {o.name for o in bpy.data.objects},
        "meshes": {m.name for m in bpy.data.meshes},
        "materials": {m.name for m in bpy.data.materials},
        "images": {i.name for i in bpy.data.images},
    }
    check(
        "failed create rolls back all datablocks",
        after == before,
        f"leaked: { {k: sorted(after[k] - before[k]) for k in after if after[k] != before[k]} }",
    )

    # ---- evaluated (modifier) footprint ----
    reset()
    c = cube("Box")
    mod = c.modifiers.new("arr", "ARRAY")
    mod.count = 2
    mod.relative_offset_displace = (1.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], texture_res=32)
    check(
        "footprint measures evaluated (modifier) geometry",
        approx(rig.footprint_radius, math.hypot(4, 2) / 2, 0.05),
        f"r={rig.footprint_radius:.3f}",
    )

    # ---- linked-library guard ----
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], texture_res=32)
    import tempfile

    lib_path = os.path.join(tempfile.gettempdir(), "btk_shadow_lib.blend")
    bpy.ops.wm.save_as_mainfile(filepath=lib_path, copy=True)
    ShadowRig.delete_rigs(delete_textures=True)  # drop the local rig
    with bpy.data.libraries.load(lib_path, link=True) as (src, dst):
        dst.objects = [n for n in src.objects if n == "Box_shadow"]
    linked = next(
        (o for o in bpy.data.objects if o.name == "Box_shadow" and o.library), None
    )
    check("library plane linked", linked is not None)
    check(
        "find_shadow_planes sees the linked plane",
        linked in ShadowRig.find_shadow_planes(),
        f"{[o.name for o in ShadowRig.find_shadow_planes()]}",
    )
    check("bake_planes skips the linked plane", ShadowRig.bake_planes() == [])
    # Its map gone: one that cannot be baked from here leaves it out, and the
    # note says why -- it said its targets were gone (mirror of mayatk's
    # locked reference).
    from unittest import mock as _link_mock

    _linked_map = ShadowRig._plane_horizon_path(linked)
    if _linked_map and os.path.exists(_linked_map):
        os.remove(_linked_map)
    if ShadowRig._HORIZON_TEX_PROP in linked:  # a plane from before shadows v3
        del linked[ShadowRig._HORIZON_TEX_PROP]
    _linked_ctx = ptk.ExportContext()
    with _link_mock.patch.object(
        ShadowRig, "bake_horizon", side_effect=RuntimeError("read-only")
    ):
        _linked_rec = ShadowRig.export_record(_linked_ctx)
    _linked_told = [n for n in _linked_ctx.notes if "Left out" in n]
    check(
        "a linked plane whose map cannot be baked is left out as linked",
        _linked_rec is None
        and len(_linked_told) == 1
        and "linked" in _linked_told[0]
        and "targets are gone" not in _linked_told[0],
        f"{_linked_rec}, {_linked_ctx.notes}",
    )
    check("delete_rigs skips the linked plane", ShadowRig.delete_rigs() == [])
    check(
        "linked plane survives the skipped teardown",
        any(o.name == "Box_shadow" and o.library for o in bpy.data.objects),
    )
    try:
        os.remove(lib_path)
    except OSError:
        pass

    # ============================ DELETE ============================
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    tex = rig.texture_path
    deleted = ShadowRig.delete_rigs([rig.shadow_plane], delete_textures=True)
    check("delete_rigs returns the plane name", deleted == ["Box_shadow"], f"{deleted}")
    check(
        "delete removes plane/group/contact",
        not any(
            bpy.data.objects.get(n)
            for n in ("Box_shadow", "Box_shadow_grp", "Box_contact_loc")
        ),
        f"{[o.name for o in bpy.data.objects]}",
    )
    check(
        "delete keeps target + shared source",
        bpy.data.objects.get("Box") is not None
        and bpy.data.objects.get("shadow_source") is not None,
    )
    check(
        "delete frees material + image datablocks",
        bpy.data.materials.get("Box_shadow_mat") is None
        and bpy.data.images.get("Box_shadow") is None,
    )
    check("delete_textures removes the PNG", not (tex and os.path.exists(tex)))
    check(
        "delete clears the metadata channel",
        ptk.SceneRecords.SHADOWS.read_text(DataNodes) is None,
    )

    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    rig.bake(1, 2)
    rig.delete()
    check(
        "baked rig still tears down fully",
        bpy.data.objects.get("Box_shadow") is None
        and bpy.data.objects.get("Box_contact_loc") is None,
    )

    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    grp = rig.shadow_plane.parent
    found = ShadowRig.find_shadow_planes([grp, rig.shadow_plane])
    check(
        "find_shadow_planes dedups an overlapping selection",
        len(found) == 1,
        f"{[o.name for o in found]}",
    )
    deleted = ShadowRig.delete_rigs([grp, rig.shadow_plane])
    check(
        "delete_rigs survives an overlapping selection",
        deleted == ["Box_shadow"] and bpy.data.objects.get("Box_shadow") is None,
        f"{deleted}",
    )
    check(
        "second delete on the stale ref no-ops (mirror of Maya)",
        ShadowRig.delete_rigs([rig.shadow_plane]) == [],
    )

    # ---- footprint includes descendants ----
    reset()
    parent = bpy.data.objects.new("Grp", None)  # empty
    bpy.context.collection.objects.link(parent)
    import bmesh

    cme = bpy.data.meshes.new("Big_mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=4.0)
    bm.to_mesh(cme)
    bm.free()
    child = bpy.data.objects.new("Big", cme)
    bpy.context.collection.objects.link(child)
    child.parent = parent
    bpy.context.view_layer.update()
    rig = ShadowRig.create([parent], texture_res=32)
    check(
        "footprint reflects descendant geometry (not the empty's unit cube)",
        rig.footprint_radius > 2.5,
        f"r={rig.footprint_radius:.3f}",
    )
    check(
        "contact uses descendant min-Z (-2)",
        approx(rig.contact.matrix_world.translation[2], -2.0),
        f"z={rig.contact.matrix_world.translation[2]:.3f}",
    )

    # ============================ HORIZON RIG ============================
    def record(name):
        payload = ptk.SceneRecords.SHADOWS.load(DataNodes)
        return {r["name"]: r for r in payload["planes"]}[name]

    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create(
        [c],
        light_pos=(5, 5, 10),
        texture_res=32,
        rig_type="horizon",
        horizon_size=32,
        horizon_spans=2,
    )
    check(
        "rig_type='horizon' bakes the map",
        rig.rig_type == "horizon"
        and rig.horizon_path.endswith("Box_horizon.png")
        and os.path.exists(rig.horizon_path),
        f"{rig.rig_type} {rig.horizon_path}",
    )
    check(
        "plane carries the type stamp",
        ShadowRig.plane_type(rig.shadow_plane) == "horizon",
    )
    plane_matches_model(rig.shadow_plane, "horizon rig")
    rec = record("Box_shadow")
    check(
        "record: type horizon, silhouette unchanged",
        "type" not in rec
        and rec["silhouette"]["texture"] == "Box_shadow.png"
        and rec["silhouette"]["draw"] is False,
        f"{rec['silhouette']}",
    )
    hz = rec["horizon"]
    check(
        "horizon block: its texture, and nothing a reader derives (mapping and "
        "encoding are the record version's, levels log2(size))",
        hz["texture"] == "Box_horizon.png"
        and not {"mapping", "encoding", "levels"} & set(hz),
        f"{hz}",
    )
    check(
        "horizon block: size / spans",
        (hz["size"], hz["spans"]) == (32, 2),
        f"{hz}",
    )
    a0, a1, b0, b1 = hz["bounds"]
    check(
        "horizon block: the footprint bounds pad the 2 m cube",
        a0 < -1.0 < 1.0 < a1 and b0 < -1.0 < 1.0 < b1,
        f"{hz['bounds']}",
    )
    # The map's own height scale, apart from the plane's live maxStretch (a
    # placement cap the artist can retune without a re-bake).
    # The 2 m cube straddles the world ground: 1 m of it stands above.
    check(
        "horizon block: the height scale is the cube's height above the ground",
        approx(hz["height_scale"], 1.0, 0.01) and approx(rec["max_stretch"], 6.0, 1e-6),
        f"height_scale {hz['height_scale']} / record max_stretch {rec['max_stretch']}",
    )
    # Blender's exporter maps local +Y to FBX -Z, so frame_b is (0, 0, -1)
    # where Maya writes (0, 0, 1) — the one axis divergence in the contract.
    check(
        "horizon block: the frame is written in FBX/glTF axes (Blender: b = -Z)",
        (hz["frame_a"], hz["frame_b"]) == ([1.0, 0.0, 0.0], [0.0, 0.0, -1.0]),
        f"{hz['frame_a']} {hz['frame_b']}",
    )
    check(
        "horizon block: frame matches the class constant",
        (tuple(hz["frame_a"]), tuple(hz["frame_b"])) == ShadowRig.HORIZON_FRAME,
    )
    check(
        "horizon block: identity rect while unpacked",
        hz["rect"] == [1.0, 1.0, 0.0, 0.0],
        f"{hz}",
    )
    hpx = ShadowRig._read_png(rig.horizon_path)
    check(
        "horizon PNG holds the K + 2 tiles, S texels square, side by side",
        hpx is not None and hpx.shape[:2] == (32, 4 * 32),
        f"{None if hpx is None else hpx.shape}",
    )
    # The map decodes back to the cube in the contact's Z-up frame: its
    # centre column is one solid span from the ground to the top.
    hmap = HeightFieldMap.from_rgba(
        hpx,
        size=hz["size"],
        spans=hz["spans"],
        bounds=hz["bounds"],
        ground=0.0,
        up=2,
        height_scale=hz["height_scale"],
    )
    check(
        "horizon PNG decodes to the cube's column",
        abs(float(hmap.lo[0, 16, 16])) < 1e-3
        and abs(float(hmap.hi[0, 16, 16]) - 1.0) < 0.01
        and bool(np.isnan(hmap.hi[1, 16, 16])),
        f"{hmap.lo[0, 16, 16]} .. {hmap.hi[0, 16, 16]}",
    )
    again = ShadowRig.from_plane(rig.shadow_plane)
    check(
        "from_plane restores the type and the map path",
        (again.rig_type, again.horizon_path) == ("horizon", rig.horizon_path),
        f"{again.rig_type} {again.horizon_path}",
    )

    # ---- Recalculate re-bakes the map only on a geometry change ----
    before = os.path.getmtime(rig.horizon_path)
    ShadowRig.refresh_silhouette([rig.shadow_plane])
    check(
        "Recalculate leaves the map alone when the geometry is unchanged",
        os.path.getmtime(rig.horizon_path) == before,
    )
    c.scale = (1.0, 1.0, 2.0)
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([rig.shadow_plane])
    check(
        "Recalculate re-bakes the map after a geometry change",
        os.path.getmtime(rig.horizon_path) > before,
        f"{os.path.getmtime(rig.horizon_path)} vs {before}",
    )
    rec = record("Box_shadow")
    # The cube scaled x2 in Z about its origin now stands 2 m above the
    # ground -- in WORLD units, since the bake runs in a rigid frame whatever
    # scale the contact empty inherits from the target.
    check(
        "the re-bake carries the scaled cube's height in world units",
        approx(rec["horizon"]["height_scale"], 2.0, 0.02),
        f"{rec['horizon']['height_scale']}",
    )
    # maxStretch is the plane's placement cap, not a scale the map is
    # encoded against: retuning it leaves the map alone.
    after = os.path.getmtime(rig.horizon_path)
    rig.shadow_plane["maxStretch"] = 3.0
    rig.shadow_plane.update_tag()
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([rig.shadow_plane])
    check(
        "retuning maxStretch does not re-bake the map (a placement cap)",
        os.path.getmtime(rig.horizon_path) == after,
        f"{os.path.getmtime(rig.horizon_path)} vs {after}",
    )
    rec = record("Box_shadow")
    check(
        "the retuned cap reaches the record",
        approx(rec["max_stretch"], 3.0, 1e-6),
        f"record {rec['max_stretch']}",
    )
    # Bug: the map's key was the targets' world geometry, while the bake reads
    # them in the contact's frame and from the ground: a moved ground never
    # re-baked the map, and a prop carried whole with its contact re-baked an
    # identical one (ShadowHorizon.bake_key). Added: 2026-12-03
    _baked = os.path.getmtime(rig.horizon_path)
    c.location = (3.0, -2.0, 0.0)
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([rig.shadow_plane])
    _carried = os.path.getmtime(rig.horizon_path)
    ShadowRig.set_ground_height([rig.shadow_plane], -0.5)
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([rig.shadow_plane])
    check(
        "a moved ground re-bakes the horizon map",
        os.path.getmtime(rig.horizon_path) > _carried,
        f"{os.path.getmtime(rig.horizon_path)} vs {_carried}",
    )
    check(
        "a prop carried whole with its contact keeps its horizon map",
        _carried == _baked,
        f"{_carried} vs {_baked}",
    )

    # ---- rebuild keeps the type and the horizon params ----
    rebuilt = ShadowRig.rebuild(rig.shadow_plane)
    check(
        "rebuild keeps the horizon type",
        rebuilt is not None and rebuilt.rig_type == "horizon",
        f"{None if rebuilt is None else rebuilt.rig_type}",
    )
    check(
        "rebuild keeps the horizon size",
        record("Box_shadow")["horizon"]["size"] == 32,
        f"{record('Box_shadow')['horizon']}",
    )

    # ============================ COMBINED RIGS ============================
    # Mirror of mayatk's: the contact hangs on what moves EVERY target (their common
    # parent, the target the others hang under, else the rig's own group at the world
    # origin), a member moved on its own re-stales the rig and Recalculate re-fits it,
    # and a member keyed on its own is warned about at create. Added: 2026-10-10.
    reset()
    setgrp = bpy.data.objects.new("Set", None)
    bpy.context.collection.objects.link(setgrp)
    c = cube("Box")
    crate = cube("Crate", loc=(3, 0, 0))
    c.parent = setgrp
    crate.parent = setgrp
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c, crate], texture_res=32)
    check(
        "combined: the contact hangs on the targets' common parent",
        rig.contact.parent is setgrp,
        rig.contact.parent.name if rig.contact.parent else None,
    )
    before = rig._contact_point()
    setgrp.location = (0.0, 2.0, 0.0)
    bpy.context.view_layer.update()
    check(
        "combined: moving the set carries the contact",
        approx(rig._contact_point()[1] - before[1], 2.0, 1e-4),
        rig._contact_point(),
    )
    # A set popping in from scale 0: Blender keeps the zero (Maya clamps it to
    # 1e-12), so the contact's frame is singular. The stale check runs from Follow
    # Source's handler and raised LinAlgError; the layout is unknowable instead.
    setgrp.scale = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    try:
        _zero = (
            rig._layout(),
            rig._layout_moved(),
            ShadowRig.silhouette_is_stale(rig.shadow_plane),
        )
        check(
            "combined: a set scaled to nothing is unknowable, not an error",
            _zero[0] == "" and _zero[1] is False,
            _zero,
        )
    except Exception as _err:  # noqa: BLE001 -- the check IS that nothing raises
        check(
            "combined: a set scaled to nothing is unknowable, not an error",
            False,
            repr(_err),
        )
    setgrp.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    cup = cube("Cup", loc=(0.0, 0.0, 1.5))
    cup.scale = (0.1, 0.1, 0.15)
    cup.parent = c
    bpy.context.view_layer.update()
    on_table = ShadowRig.create([c, cup], texture_res=32, source_name="lamp")
    check(
        "combined: a prop on a table hangs it on the table",
        on_table.contact.parent is c,
        on_table.contact.parent.name if on_table.contact.parent else None,
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    reset()
    a = cube("Left")
    b = cube("Right", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    loose = ShadowRig.create(
        [a, b], texture_res=32, rig_type="horizon", horizon_size=32, horizon_spans=2
    )
    check(
        "combined: nothing shared hangs it in the rig's own group",
        loose.contact.parent is loose.group,
        loose.contact.parent.name if loose.contact.parent else None,
    )
    plane = loose.shadow_plane
    check("combined: fresh after create", not ShadowRig.silhouette_is_stale(plane))
    radius = float(plane["footprintRadius"])
    baked = os.path.getmtime(loose.horizon_path)
    b.location = (8.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    check(
        "combined: a member moved on its own is stale",
        ShadowRig.silhouette_is_stale(plane),
    )
    check("combined: Recalculate takes it", ShadowRig.recalculate_stale() == [plane])
    bpy.context.view_layer.update()
    cp = ShadowRig.from_plane(plane)._contact_point()
    check(
        "combined: the contact back on the set's base",
        approx(cp[0], 4.0, 1e-3)
        and approx(cp[1], 0.0, 1e-3)
        and approx(cp[2], -1.0, 1e-3),
        cp,
    )
    check(
        "combined: the bounding cylinder re-measured",
        float(plane["footprintRadius"]) > radius + 1.5,
        (radius, float(plane["footprintRadius"])),
    )
    check("combined: the map re-baked", os.path.getmtime(loose.horizon_path) > baked)
    check("combined: fresh after", not ShadowRig.silhouette_is_stale(plane))
    # The group held the contact too, so it was kept, empty (mirror of Maya's).
    plane_name = plane.name
    deleted = ShadowRig.delete_rigs([plane], delete_textures=True)
    left = [o.name for o in bpy.data.objects]
    check(
        "combined: deleting it over targets sharing no parent leaves no group",
        deleted == [plane_name]
        and not [n for n in left if n.endswith(("_shadow_grp", "_contact_loc"))]
        and {"Left", "Right"} <= set(left),
        left,
    )

    reset()
    import logging as _combined_logging

    class _Grab(_combined_logging.Handler):
        def __init__(self):
            super().__init__(level=_combined_logging.WARNING)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    c = cube("Box")
    crate = cube("Crate", loc=(3, 0, 0))
    crate.keyframe_insert("location", index=0, frame=1)
    crate.location.x = 6.0
    crate.keyframe_insert("location", index=0, frame=10)
    bpy.context.view_layer.update()
    grab = _Grab()
    ShadowRig.logger.addHandler(grab)
    try:
        ShadowRig.create([c, crate], texture_res=32)
    finally:
        ShadowRig.logger.removeHandler(grab)
    check(
        "combined: a member keyed on its own warns, naming Per object",
        any("Crate" in m and "Per object" in m for m in grab.messages),
        grab.messages,
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # A map the delete cannot remove (held open elsewhere, read-only) stays on
    # disk, named in a warning, where it passed in silence.
    from unittest import mock as _held_mock

    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    held = rig.texture_path
    grab = _Grab()
    ShadowRig.logger.addHandler(grab)
    try:
        with _held_mock.patch("os.remove", side_effect=PermissionError(13, "in use")):
            ShadowRig.delete_rigs([rig.shadow_plane], delete_textures=True)
    finally:
        ShadowRig.logger.removeHandler(grab)
    check(
        "a map the delete cannot remove stays, named in a warning",
        os.path.exists(held) and any(os.path.basename(held) in m for m in grab.messages),
        grab.messages,
    )
    ptk.FileUtils.remove_files([held])

    # ============================ PER OBJECT + ATLAS ============================
    reset()
    c = cube("Box")
    other = cube("Crate", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    rigs = ShadowRig.create_per_object(
        [c, other], [ShadowRig.DEFAULT_SOURCE_NAME], texture_res=32
    )
    check(
        "create_per_object builds one rig per target",
        [r.shadow_plane.name for r in rigs] == ["Box_shadow", "Crate_shadow"],
        f"{[r.shadow_plane.name for r in rigs]}",
    )
    check(
        "each per-object rig gets its own contact",
        sorted(record(n)["contact"] for n in ("Box_shadow", "Crate_shadow"))
        == ["Box_contact_loc", "Crate_contact_loc"],
        f"{[record(n)['contact'] for n in ('Box_shadow', 'Crate_shadow')]}",
    )

    packed = ShadowRig.pack_atlas([r.shadow_plane for r in rigs])
    atlas = packed["projected"]
    check(
        "pack_atlas writes one silhouette atlas",
        atlas.endswith("shadow_atlas_projected.png") and os.path.exists(atlas),
        f"{packed}",
    )
    apx = ShadowRig._read_png(atlas)
    check(
        "the atlas is two 32 px cells side by side",
        apx is not None and apx.shape[:2] == (32, 64),
        f"{None if apx is None else apx.shape}",
    )
    box, crate = rigs[0].shadow_plane, rigs[1].shadow_plane
    check("the plane is marked atlased", ShadowRig.plane_is_atlased(box))
    check(
        "the material samples the atlas image",
        ShadowRig._plane_texture_image(box).name == "shadow_atlas_projected",
        f"{ShadowRig._plane_texture_image(box).name}",
    )
    # The plane's own PNG is still what the record and Recalculate use.
    check(
        "the plane's OWN png still resolves while packed",
        os.path.basename(ShadowRig._plane_texture_path(box)) == "Box_shadow.png",
        f"{ShadowRig._plane_texture_path(box)}",
    )
    rec = record("Box_shadow")
    check(
        "record: texture stays the plane's own, atlas rides its own block",
        rec["silhouette"]["texture"] == "Box_shadow.png"
        and rec["silhouette"]["atlas"]["texture"] == "shadow_atlas_projected.png",
        f"{rec['silhouette'].get('atlas')}",
    )
    sx, sy, ox, oy = rec["silhouette"]["atlas"]["rect"]
    check(
        "the published rect is a gutter-inset half", sx < 0.5, f"{rec['silhouette']['atlas']['rect']}"
    )
    uvs = [
        (float(lp.uv[0]), float(lp.uv[1])) for lp in box.data.uv_layers["UVMap"].data
    ]
    check(
        "the quad's UVs are remapped into the inset rect",
        all(
            ox - 1e-6 <= u <= ox + sx + 1e-6 and oy - 1e-6 <= v <= oy + sy + 1e-6
            for u, v in uvs
        ),
        f"{[tuple(round(x, 4) for x in uv) for uv in uvs]}",
    )

    def cells():
        data = ShadowRig._read_png(atlas)
        return data[0:32, 0:32], data[0:32, 32:64]

    def tile(plane):
        return ShadowRig._read_png(ShadowRig._plane_texture_path(plane))

    box_cell, crate_cell = cells()
    check(
        "each atlas cell holds that plane's own tile",
        bool((box_cell == tile(box)).all()) and bool((crate_cell == tile(crate)).all()),
    )
    crate_before = crate_cell
    bpy.data.objects["shadow_source"].location = (-6.0, -6.0, 4.0)
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([box])
    box_cell, crate_cell = cells()
    check(
        "Recalculate rewrites one tile in place (the atlas is not repacked)",
        ShadowRig._read_png(atlas).shape[:2] == (32, 64),
    )
    check(
        "the rewritten cell is the plane's new tile",
        bool((box_cell == tile(box)).all()),
    )
    check(
        "the other plane's cell is byte-identical",
        bool((crate_cell == crate_before).all()),
    )
    check(
        "the material still samples the atlas",
        ShadowRig._plane_texture_image(box).name == "shadow_atlas_projected",
    )
    # A packed plane is drawn at its tile's size, whatever size is asked (Set
    # Source passes the panel's resolution): said, and its PNG and its cell
    # stay alike. Bug: drawn at the size asked, the atlas refused the tile.
    grab = _Grab()
    ShadowRig.logger.addHandler(grab)
    try:
        sized = ShadowRig.refresh_silhouette([box], size=64)
    except ValueError as error:
        sized = error
    finally:
        ShadowRig.logger.removeHandler(grab)
    check(
        "Recalculate at another size draws a packed tile at its packed size, and says so",
        sized == [box]
        and tile(box).shape[:2] == (32, 32)
        and any("32" in m for m in grab.messages),
        f"{sized} {tile(box).shape} {grab.messages}",
    )
    check(
        "the plane's cell is its tile after that Recalculate",
        cells()[0].shape == tile(box).shape and bool((cells()[0] == tile(box)).all()),
    )
    # With the atlas gone from disk the re-bake cannot rewrite the tile, and
    # says so, naming it, where it passed in silence.
    os.replace(atlas, atlas + ".aside")
    grab = _Grab()
    ShadowRig.logger.addHandler(grab)
    try:
        ShadowRig.refresh_silhouette([box])
    finally:
        ShadowRig.logger.removeHandler(grab)
        os.replace(atlas + ".aside", atlas)
    check(
        "Recalculate with the atlas gone names it in a warning",
        any(os.path.basename(atlas) in m for m in grab.messages),
        grab.messages,
    )
    # Unpack restores unit UVs and the plane's own image.
    ShadowRig.unpack_atlas([box, crate])
    check("unpack clears the atlas stamp", not ShadowRig.plane_is_atlased(box))
    check(
        "unpack restores unit UVs",
        sorted(
            (round(float(lp.uv[0]), 6), round(float(lp.uv[1]), 6))
            for lp in box.data.uv_layers["UVMap"].data
        )
        == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)],
        f"{[tuple(round(float(x), 4) for x in lp.uv) for lp in box.data.uv_layers['UVMap'].data]}",
    )
    check(
        "unpack rebinds the plane's own image",
        ShadowRig._plane_texture_image(box).name == "Box_shadow",
        f"{ShadowRig._plane_texture_image(box).name}",
    )
    check(
        "unpack drops the atlas block from the record",
        "atlas" not in record("Box_shadow")["silhouette"],
    )

    # ---- a packed plane whose tile PNG vanished leaves the atlas ----
    # Its rect would otherwise be handed to another plane by the next repack,
    # and it would render that prop's shadow.
    reset()
    c = cube("Box")
    other = cube("Crate", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    rigs = ShadowRig.create_per_object([c, other], ["shadow_source"], texture_res=32)
    box, crate = rigs[0].shadow_plane, rigs[1].shadow_plane
    ShadowRig.pack_atlas([box, crate])
    os.remove(ShadowRig._plane_texture_path(box))
    ShadowRig.pack_atlas([crate])
    check(
        "a plane whose tile PNG is gone leaves the atlas",
        not ShadowRig.plane_is_atlased(box),
    )
    check(
        "the dropped plane's record loses its atlas block",
        "atlas" not in record("Box_shadow")["silhouette"],
    )
    check(
        "the dropped plane is back on unit UVs",
        sorted(
            (round(float(lp.uv[0]), 6), round(float(lp.uv[1]), 6))
            for lp in box.data.uv_layers["UVMap"].data
        )
        == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)],
        f"{[tuple(round(float(x), 4) for x in lp.uv) for lp in box.data.uv_layers['UVMap'].data]}",
    )
    check(
        "the dropped plane samples its own image again",
        ShadowRig._plane_texture_image(box).name == "Box_shadow",
        f"{ShadowRig._plane_texture_image(box).name}",
    )
    # The survivor keeps its own tile, now the only one in the atlas: a single
    # 32 px cell, inset by the gutter on each side.
    check(
        "the survivor stays packed at the single-cell rect",
        ShadowRig.plane_is_atlased(crate)
        and approx(
            record("Crate_shadow")["silhouette"]["atlas"]["rect"][0],
            (32 - 2 * ShadowAtlas.GUTTER) / 32,
            1e-6,
        ),
        f"{record('Crate_shadow')['silhouette']['atlas']['rect']}",
    )
    survivor = ShadowRig._read_png(ShadowRig._atlas_path("projected"))
    check(
        "the survivor's cell still holds its own tile",
        bool(
            (
                survivor[0:32, 0:32]
                == ShadowRig._read_png(ShadowRig._plane_texture_path(crate))
            ).all()
        ),
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ---- horizon maps pack into their own atlas ----
    reset()
    c = cube("Box")
    other = cube("Crate", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    rigs = ShadowRig.create_per_object(
        [c, other],
        ["shadow_source"],
        texture_res=32,
        rig_type="horizon",
        horizon_size=32,
        horizon_spans=2,
    )
    packed = ShadowRig.pack_atlas([r.shadow_plane for r in rigs])
    check(
        "both kinds pack into their own atlas",
        sorted(packed) == ["horizon", "projected"],
        f"{sorted(packed)}",
    )
    hz = record("Box_shadow")["horizon"]
    # A data map's rect is the block's EXACT rect, never gutter-inset: two
    # 128 x 32 blocks in a 256 x 32 atlas are each exactly half its width.
    check(
        "the horizon block names the horizon atlas and its exact packed rect",
        hz["texture"] == "shadow_atlas_horizon.png"
        and approx(hz["rect"][0], 0.5, 1e-6)
        and approx(hz["rect"][1], 1.0, 1e-6),
        f"{hz['texture']} {hz['rect']}",
    )
    check(
        "the horizon frame survives packing",
        (hz["frame_a"], hz["frame_b"]) == ([1.0, 0.0, 0.0], [0.0, 0.0, -1.0]),
    )
    # Deleting one rig repacks the survivor alone (a full-width rect).
    ShadowRig.delete_rigs([rigs[0].shadow_plane])
    hz = record("Crate_shadow")["horizon"]
    check(
        "deleting a packed rig repacks the survivor alone",
        hz["rect"][0] > 0.9,
        f"{hz['rect']}",
    )
    ShadowRig.delete_rigs(None, delete_textures=True)
    for kind, path in packed.items():
        check(
            f"the {kind} atlas is removed once nothing samples it",
            not os.path.exists(path),
            path,
        )

    # ---- a map of the name no plane reads is another file's ----
    # Bug: a rig wrote its maps under fixed names into the project's texture
    # folder, which the project's files share: a second file's Box rig wrote
    # over the first's Box_shadow.png and its atlases, and an unpack or a
    # delete then removed the atlas the first file samples. Fixed: 2026-12-02
    reset()
    _folder = ShadowRig.default_texture_dir()
    theirs = [
        os.path.join(_folder, n)
        for n in ("Box_shadow.png", "Box_horizon.png", *ShadowRig.ATLAS_BASENAMES.values())
    ]
    for path in theirs:
        with open(path, "wb") as fh:
            fh.write(b"another file's map")
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create(
        [c],
        light_pos=(5, 5, 10),
        texture_res=32,
        rig_type="horizon",
        horizon_size=32,
        horizon_spans=2,
    )
    plane = rig.shadow_plane
    check(
        "a new rig's maps take the first free names",
        (os.path.basename(rig.texture_path), os.path.basename(rig.horizon_path))
        == ("Box_shadow_1.png", "Box_horizon_1.png"),
        f"{rig.texture_path} {rig.horizon_path}",
    )
    packed = ShadowRig.pack_atlas([plane])
    check(
        "a new atlas takes the first free names",
        sorted(os.path.basename(p) for p in packed.values())
        == ["shadow_atlas_horizon_1.png", "shadow_atlas_projected_1.png"],
        f"{packed}",
    )
    check("a repack rewrites the file's own atlases", ShadowRig.pack_atlas([plane]) == packed)
    # Recalculate re-rasters, and re-bakes a changed target, over the rig's own maps.
    c.scale.z = 1.5
    bpy.context.view_layer.update()
    ShadowRig.refresh_silhouette([plane])
    check(
        "Recalculate writes over the rig's own maps",
        (
            os.path.basename(ShadowRig._plane_texture_path(plane)),
            os.path.basename(ShadowRig._plane_horizon_path(plane)),
        )
        == ("Box_shadow_1.png", "Box_horizon_1.png"),
    )
    ShadowRig.unpack_atlas([plane])
    check(
        "the file's own atlases go once nothing samples them",
        not any(os.path.exists(p) for p in packed.values()),
        f"{packed}",
    )
    ShadowRig.delete_rigs([plane], delete_textures=True)
    check("delete_textures removes the rig's own maps", not os.path.exists(rig.texture_path))
    _intact = []
    for path in theirs:
        with open(path, "rb") as fh:
            _intact.append(fh.read() == b"another file's map")
    check(
        "another file's maps of those names are never written over or removed",
        all(_intact),
        f"{_intact}",
    )

    # ---- delete_textures spares a map another plane reads ----
    # A duplicated rig reads its source's maps: deleting one with its textures
    # left the other's silhouette gone. Fixed: 2026-12-02
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32)
    twin = rig.shadow_plane.copy()
    bpy.context.collection.objects.link(twin)

    def _same(a, b):
        return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(
            os.path.abspath(b)
        )

    check(
        "a duplicated plane reads its source's silhouette",
        _same(ShadowRig._plane_texture_path(twin), rig.texture_path),
        f"{ShadowRig._plane_texture_path(twin)} {rig.texture_path}",
    )
    ShadowRig.delete_rigs([rig.shadow_plane], delete_textures=True)
    check(
        "delete_textures spares a map another plane reads",
        os.path.exists(rig.texture_path),
        rig.texture_path,
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ========== PREVIEW HYGIENE: a pass never packs; a discard spares the atlas ==========
    # What tentacle's Shadow Rig panel runs (its panel half: tentacle's
    # test_shadow_rig_panel.py): a preview pass builds per-object rigs and never packs --
    # the atlas is one shared file -- and the commit packs the scene; a discarded pass's
    # rollback leaves its PNGs, which delete_orphaned_textures removes, sparing every file
    # a surviving plane uses.
    reset()
    c = cube("Box")
    other = cube("Crate", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    for target in (c, other):  # Planes: Per object
        ShadowRig.create_for_sources(
            [target], [ShadowRig.DEFAULT_SOURCE_NAME], texture_res=32
        )
    atlas_path = ShadowRig._atlas_path("projected")
    check(
        "a pass builds every plane",
        len(ShadowRig.find_shadow_planes()) == 2,
        f"{[p.name for p in ShadowRig.find_shadow_planes()]}",
    )
    check(
        "building never writes the atlas (a shared file)",
        not os.path.exists(atlas_path)
        and not any(
            ShadowRig.plane_is_atlased(p) for p in ShadowRig.find_shadow_planes()
        ),
        atlas_path,
    )
    ShadowRig.pack_atlas(ShadowRig.find_shadow_planes())  # the commit's pack
    check(
        "the commit's pack packs the committed rigs",
        os.path.exists(atlas_path)
        and all(ShadowRig.plane_is_atlased(p) for p in ShadowRig.find_shadow_planes()),
    )

    committed = ShadowRig._read_png(atlas_path)
    kept = [ShadowRig._plane_texture_path(p) for p in ShadowRig.find_shadow_planes()]
    third = cube("Prop", loc=(-4, 0, 0))
    bpy.context.view_layer.update()
    rehearsal = ShadowRig.create_for_sources(
        [third], [ShadowRig.DEFAULT_SOURCE_NAME], texture_res=32
    )
    written = [p for r in rehearsal for p in (r.texture_path, r.horizon_path) if p]
    # The Preview's rollback, then the panel's discard hook.
    ShadowRig.delete_rigs([r.shadow_plane for r in rehearsal])
    ShadowRig.refresh_export_metadata()
    removed = ShadowRig.delete_orphaned_textures(written + kept)
    check(
        "a discarded pass leaves the committed atlas byte-identical",
        bool((ShadowRig._read_png(atlas_path) == committed).all()),
    )
    check(
        "the committed rigs are still packed after the discard",
        len(ShadowRig.find_shadow_planes()) == 2
        and all(ShadowRig.plane_is_atlased(p) for p in ShadowRig.find_shadow_planes()),
    )
    check(
        "delete_orphaned_textures removes only the pass's own png",
        removed == written
        and bool(written)
        and not any(os.path.exists(p) for p in written)
        and all(os.path.exists(p) for p in kept),
        f"removed={removed} written={written}",
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ---- what the panel reads through the engine: casters, a source by name, sources ----
    reset()
    c = cube("Box")
    key_sun = sun("KeySun")
    lamp = ShadowRig.ensure_source("lamp")
    bpy.context.view_layer.update()
    check(
        "shadow_targets: the meshes, never the source or a light",
        ShadowRig.shadow_targets([c, key_sun, lamp], ["lamp"]) == [c],
    )
    try:
        ShadowRig.shadow_targets([lamp], ["lamp"])
        refusal = ""
    except ValueError as e:
        refusal = str(e)
    check(
        "shadow_targets: a selection of only the source is refused, saying so",
        "shadow source itself" in refusal,
        refusal,
    )
    check(
        "find_source: the object by its name; None when there is none",
        ShadowRig.find_source("lamp") == lamp and ShadowRig.find_source("no_such") is None,
    )
    bpy.ops.object.select_all(action="DESELECT")
    key_sun.select_set(True)
    check(
        "source_selection: the selected objects' names, no fixture",
        ShadowRig.source_selection() == ([key_sun.name], []),
        f"{ShadowRig.source_selection()}",
    )
    language, refusal = ShadowPreview.language()
    check(
        "ShadowPreview.language: no GPU backend headless, and the refusal says so",
        language is None and "background" in refusal,
        refusal,
    )
    reset()

    # ---------------------------------------------------------- softness
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5.0, 5.0, 10.0), texture_res=64)
    plane = rig.shadow_plane
    source = rig.light
    sharp = alpha_of(bpy.data.images.load(rig.texture_path, check_existing=False))
    check("an empty source has no Softness", ShadowRig.source_softness(source) is None)
    check("and no size", ShadowRig.source_size(source) == 0.0)
    lit = ShadowRig.set_source_softness(source, 3.0)
    check("Softness reports the planes the source lights", lit == [plane], f"{lit}")
    check("Softness reads back", ShadowRig.source_softness(source) == 3.0)
    check("Softness is the source's size", ShadowRig.source_size(source) == 3.0)
    ShadowRig.refresh_silhouette([plane])
    check("Recalculate stamps it on the plane", approx(plane["sourceSize"], 3.0, 1e-6))
    soft = alpha_of(bpy.data.images.load(rig.texture_path, check_existing=False))
    partial = lambda a: int(((a * 255 > 12) & (a * 255 < 243)).sum())  # noqa: E731
    check(
        "a soft source draws a penumbra",
        partial(soft) > partial(sharp) * 1.3,
        f"{partial(soft)} vs {partial(sharp)}",
    )
    check(
        "the record carries it",
        ShadowRig.plane_record(plane)["source_size"] == 3.0,
    )
    ShadowRig.set_source_softness(source, 0.0)
    check(
        "0 is a sharp override, not absence", ShadowRig.source_softness(source) == 0.0
    )
    try:
        ShadowRig.set_source_softness(None, 1.0)
        check("a missing source is refused", False)
    except ValueError:
        check("a missing source is refused", True)
    sun_data = bpy.data.lights.new("softSun", type="SUN")
    sun = bpy.data.objects.new("softSun", sun_data)
    bpy.context.scene.collection.objects.link(sun)
    rig2 = ShadowRig.create([c], source_name=sun.name, texture_res=64)
    ShadowRig.set_source_softness(sun, 2.0)
    check(
        "a sun takes Softness in degrees",
        approx(ShadowRig.source_size(sun), math.radians(2.0), 1e-9),
    )
    ShadowRig.refresh_silhouette([rig2.shadow_plane])
    check(
        "the record carries the angle",
        approx(
            ShadowRig.plane_record(rig2.shadow_plane)["source_angle"],
            round(math.radians(2.0), 6),
            1e-6,
        ),
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ------------------------------------------------------ follow source
    reset()
    c = cube("Box")
    post = cube("Post", loc=(0.7, -0.7, 1.0))
    post.scale = (0.3, 0.3, 2.0)  # 0.6 x 0.6 x 4
    post.parent = c
    bpy.context.view_layer.update()
    # The event queues the pass on a bpy timer, which a --background run
    # never services: the queued flag is the observable, the pass is driven.
    ShadowRig.auto_recalculate(True)
    try:
        check("Follow Source reports on", ShadowRig.auto_recalculate_enabled())
        rig = ShadowRig.create([c], light_pos=(5.0, 5.0, 10.0), texture_res=64)
        plane, source = rig.shadow_plane, rig.light
        check("create watches its source", source.name in ShadowRig._auto_watched)
        before = open(rig.texture_path, "rb").read()
        check(
            "nothing moved: nothing recalculated", ShadowRig.recalculate_stale() == []
        )
        source.location.x += 0.05
        bpy.context.view_layer.update()
        ShadowRig._on_depsgraph()  # what the DepsgraphUpdated event does
        check("a moved source queues one pass", ShadowRig._auto_pending)
        ShadowRig._auto_pending = False
        ShadowRig._on_depsgraph()
        check("an unmoved source queues none", not ShadowRig._auto_pending)
        check("a nudge is under 2 deg", ShadowRig.recalculate_stale() == [])
        source.location = (-5.0, -5.0, 10.0)
        bpy.context.view_layer.update()
        done = ShadowRig.recalculate_stale()
        check("a real move re-renders", done == [plane], f"{done}")
        check("the PNG changed", open(rig.texture_path, "rb").read() != before)
        check(
            "and is fresh by the auto rule",
            not ShadowRig.silhouette_is_stale(
                plane, degrees=ShadowRig.AUTO_RECALCULATE_DEG, distance=0.1
            ),
        )
        stamped = float(plane[ShadowRig._DISTANCE_PROP])
        check("the distance is stamped", stamped > 0.0, f"{stamped}")
        source.location = (-10.0, -10.0, 20.0)
        bpy.context.view_layer.update()
        check(
            "same bearing: not stale by bearing",
            not ShadowRig.silhouette_is_stale(plane),
        )
        check(
            "but stale by distance",
            ShadowRig.silhouette_is_stale(plane, distance=0.1),
        )
        check("distance re-renders", ShadowRig.recalculate_stale() == [plane])
        restamped = float(plane[ShadowRig._DISTANCE_PROP])
        check(
            "the distance restamps",
            restamped > 1.5 * stamped
            and approx(restamped, rig._source_distance(), 1e-3),
            f"{restamped} vs {rig._source_distance()}",
        )
        # a parent's move moves the world matrix the watcher compares
        grp = bpy.data.objects.new("lightRig", None)
        bpy.context.scene.collection.objects.link(grp)
        source.parent = grp
        bpy.context.view_layer.update()
        ShadowRig._watch_nodes([source])
        grp.location.z += 3.0
        bpy.context.view_layer.update()
        ShadowRig._on_depsgraph()
        check("a parent's move queues a pass too", ShadowRig._auto_pending)
        # the target is watched too: carried to another bearing under the
        # source, or turned, its silhouette is another projection
        ShadowRig._auto_pending = False
        check("create watches its target", c.name in ShadowRig._auto_watched)
        c.location.x += 6.0
        bpy.context.view_layer.update()
        ShadowRig._on_depsgraph()
        check("a target's move queues a pass too", ShadowRig._auto_pending)
        ShadowRig._auto_pending = False
        check("and re-renders", ShadowRig.recalculate_stale() == [plane])
        c.rotation_euler.z += math.pi / 2
        bpy.context.view_layer.update()
        ShadowRig._on_depsgraph()
        check("a target's turn queues a pass too", ShadowRig._auto_pending)
        ShadowRig._auto_pending = False
        check(
            "a turned target is stale (the bearing is stamped in its frame)",
            ShadowRig.silhouette_is_stale(
                plane, degrees=ShadowRig.AUTO_RECALCULATE_DEG
            ),
        )
        check("and re-renders", ShadowRig.recalculate_stale() == [plane])
        check(
            "then is fresh",
            not ShadowRig.silhouette_is_stale(
                plane, degrees=ShadowRig.AUTO_RECALCULATE_DEG
            ),
        )
    finally:
        ShadowRig._auto_pending = False
        ShadowRig.auto_recalculate(False)
        while bpy.app.timers.is_registered(ShadowRig._auto_fire):
            bpy.app.timers.unregister(ShadowRig._auto_fire)
    check("off: nothing watched", ShadowRig._auto_watched == {})
    source.location = (30.0, 30.0, 10.0)
    bpy.context.view_layer.update()
    check("the check itself still works", ShadowRig.recalculate_stale() == [plane])
    ShadowRig._on_depsgraph()
    check("off: no pass", not ShadowRig._auto_pending)
    ShadowRig.delete_rigs(None, delete_textures=True)

    # =========================== LIVE PLANE EXPORT ===========================
    # A live plane renders through an Emission / Transparent mix with no
    # Principled BSDF, and the FBX exporter and MatManifest find a material's
    # textures through a Principled only: its FBX carried a bare material and
    # its GLB a 0.8-grey quad at the fade's alpha, no silhouette (measured
    # 2026-10-16; mayatk's plane wears the PNG as its base colour). The export
    # view is an INACTIVE second output sharing the render's image node, so the
    # viewport is untouched and a re-render or an atlas rebind reaches it too.
    from blendertk.env_utils.fbx_utils import FbxUtils
    from blendertk.env_utils.material_records import MaterialRecords
    from blendertk.mat_utils.mat_manifest import MatManifest

    def fed_by(socket):
        return socket.links[0].from_node if socket.is_linked else None

    def export_view(material):
        """``(active outputs, the Principled the inactive output reads)``."""
        nodes = material.node_tree.nodes
        outs = [n for n in nodes if n.type == "OUTPUT_MATERIAL"]
        idle = [n for n in outs if not n.is_active_output]
        bsdf = fed_by(idle[0].inputs["Surface"]) if len(idle) == 1 else None
        return [n for n in outs if n.is_active_output], bsdf

    reset()
    c = cube("LiveBox")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    plane, live_mat = rig.shadow_plane, rig.material
    tex = live_mat.node_tree.nodes.get("shadow_tex")
    active, bsdf = export_view(live_mat)
    surface = MaterialRecords._surface_shader(live_mat.node_tree)
    check(
        "a live plane still renders its Emission / Transparent mix",
        len(active) == 1
        and surface is not None
        and surface.type == "MIX_SHADER"
        and MaterialRecords._is_unlit(live_mat),
        f"{[(n.name, n.is_active_output) for n in active]}",
    )
    check(
        "...and an inactive output's Principled reads the SAME image node",
        bsdf is not None
        and bsdf.type == "BSDF_PRINCIPLED"
        and fed_by(bsdf.inputs["Base Color"]) == tex
        and fed_by(bsdf.inputs["Alpha"]) == tex,
        f"{bsdf.name if bsdf else None}",
    )
    silhouette = ShadowRig._plane_texture_path(plane)
    check(
        "MatManifest finds a live plane's silhouette as its base colour",
        os.path.normcase(
            (MatManifest.build([plane])["materials"].get(live_mat.name) or {}).get(
                "baseColor", ""
            )
        )
        == os.path.normcase(silhouette),
        f"{MatManifest.build([plane])}",
    )
    fade = MaterialRecords._opacity_factor(live_mat)
    with ptk.TempArtifacts("btk_live_plane_glb", policy="scoped") as glb_tmp:
        fbx_path = os.path.join(glb_tmp.dir_path(), "live.fbx")
        glb_path = os.path.join(glb_tmp.dir_path(), "live.glb")
        # The GLB states what its FBX states: the write's own materials record
        # (unlit, blended, the fade), published for the write by the bracket
        # and shipped on its carrier -- the build is handed nothing beside it.
        with FbxUtils.export_prepared(
            FbxUtils.export_context(mode=ptk.ExportContext.HANDOFF),
            only=[ptk.SceneRecords.MATERIALS],
        ):
            FbxUtils.export(
                filepath=fbx_path,
                objects=[c, plane, DataNodes.get_export_node(create=False)],
                path_mode="COPY",
                embed_textures=True,
            )
        ptk.GlbPipeline.build(fbx_path, dst=glb_path)
        with ptk.MeshConvert.open_glb(glb_path) as edit:
            gltf = edit.gltf
            glb_node = next(
                (n for n in gltf.get("nodes", []) if n.get("name") == plane.name),
                {},
            )
            prims = (
                gltf["meshes"][glb_node["mesh"]].get("primitives") or [{}]
                if "mesh" in glb_node
                else [{}]
            )
            glb_mat = (
                gltf["materials"][prims[0]["material"]]
                if "material" in prims[0]
                else {}
            )
            img_idx = edit.base_color_image(glb_mat)
            label = edit.image_label(img_idx) if img_idx is not None else ""
    pbr = glb_mat.get("pbrMetallicRoughness") or {}
    factor = pbr.get("baseColorFactor") or [1.0, 1.0, 1.0, 1.0]
    check(
        "a live plane's GLB samples its silhouette as the base colour",
        os.path.splitext(os.path.basename(label))[0]
        == os.path.splitext(os.path.basename(silhouette))[0],
        f"{label!r}, {glb_mat}",
    )
    check(
        "...in its own colour, unlit, blended, the fade its factor's alpha",
        factor[:3] == [1.0, 1.0, 1.0]
        and approx(factor[3], 1.0 if fade is None else fade, 1e-3)
        and glb_mat.get("alphaMode") == "BLEND"
        and "KHR_materials_unlit" in (glb_mat.get("extensions") or {}),
        f"{factor}, fade {fade}, {glb_mat.get('alphaMode')}",
    )
    # Recalculate at a new size recreates the image datablock. Removed bare, it
    # left the plane's image node EMPTY (the render and the export both
    # sampled nothing); the new datablock takes its users over.
    ShadowRig.refresh_silhouette([plane], size=32)
    tex = live_mat.node_tree.nodes.get("shadow_tex")
    _active, bsdf = export_view(live_mat)
    check(
        "a re-render at a new size keeps the plane's image node bound",
        tex.image is not None and tuple(tex.image.size) == (32, 32),
        f"{tuple(tex.image.size) if tex.image else None}",
    )
    check(
        "...and the export reads that same node",
        bsdf is not None and fed_by(bsdf.inputs["Base Color"]) == tex,
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ============================ DETACH TO PLANE ============================
    # Mirror of mayatk's ``TestDetachPlanes`` / ``TestUnlitMaterials``: a rig whose
    # links were broken on purpose becomes one quad, one unlit material and one
    # PNG with the fade multiplied in -- no drivers, no stamps for an exporter.
    from blendertk.env_utils.material_records import MaterialRecords
    from blendertk.mat_utils.mat_manifest import MatManifest
    from blendertk.rig_utils._rig_utils import RigUtils

    reset()
    c = cube("DetBox")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=64)
    plane = rig.shadow_plane
    plane_name = plane.name
    check(
        "plane_materials names the material each plane wears",
        [m.name for m in ShadowRig.plane_materials()] == [rig.material.name],
        f"{[m.name for m in ShadowRig.plane_materials()]}",
    )
    decal = cube("UnlitDecal", loc=(6, 0, 0))
    flat = bpy.data.materials.new("flatMat")
    MatUtils.get_node_tree(flat, create=True)
    flat_nt = flat.node_tree
    flat_nt.nodes.clear()
    flat_out = flat_nt.nodes.new("ShaderNodeOutputMaterial")
    flat_nt.links.new(
        flat_out.inputs["Surface"],
        flat_nt.nodes.new("ShaderNodeEmission").outputs[0],
    )
    decal.data.materials.append(flat)
    lit = bpy.data.materials.new("litOnPlane")
    MatUtils.get_node_tree(lit, create=True)
    plane.data.materials.append(lit)  # a Principled a shadow plane wears is unlit too
    unlit = {
        e["name"] for e in MaterialRecords.entries([c, plane, decal]) if e.get("unlit")
    }
    check(
        "a shadow plane's materials and an Emission material read unlit",
        unlit == {rig.material.name, "litOnPlane", "flatMat"},
        f"{sorted(unlit)}",
    )
    plane.data.materials.pop()
    bpy.data.materials.remove(lit)

    source = ShadowRig._plane_texture_path(plane)
    peak = int(ShadowRig._read_png(source)[..., 3].max())
    # Its links broken by hand, as on the production plane: the fade holds a
    # value of its own.
    cut_fade(plane, 0.5)
    bpy.context.view_layer.update()
    world = ev(plane).matrix_world.copy()
    contact_name, old_mat = rig.contact.name, rig.material.name
    group = plane.parent

    result = ShadowRig.detach_planes([plane])

    check("detach names the plane", list(result) == [plane_name], f"{result}")
    path = result.get(plane_name, "")
    detached = ShadowRig._read_png(path) if os.path.isfile(path) else None
    check(
        "the PNG carries the fade in its alpha",
        detached is not None
        and abs(int(detached[..., 3].max()) - round(peak * 0.5)) <= 1,
        f"peak {peak} -> {None if detached is None else int(detached[..., 3].max())}",
    )
    check(
        "...written beside the silhouette with the suffix",
        path.endswith("_plane.png")
        and os.path.dirname(path) == os.path.dirname(source),
        path,
    )
    check("it is no longer a shadow plane", ShadowRig.find_shadow_planes() == [])
    ad = plane.animation_data
    check("no drivers are left on it", not (ad and ad.drivers))
    check(
        "no rig property is left on it",
        list(plane.keys()) == [],
        f"{list(plane.keys())}",
    )
    check(
        "...nor the driven intermediates on its group",
        group is not None
        and not [k for k in group.keys() if k in ShadowRig._rig_attr_names()],
        f"{list(group.keys()) if group else None}",
    )
    check(
        "the contact empty and the old material are gone",
        bpy.data.objects.get(contact_name) is None
        and bpy.data.materials.get(old_mat) is None,
    )
    bpy.context.view_layer.update()
    moved = max(
        abs(a - b)
        for ra, rb in zip(ev(plane).matrix_world, world)
        for a, b in zip(ra, rb)
    )
    check("it stays where the rig left it", moved < 1e-5, f"{moved}")
    mats = [m for m in plane.data.materials if m]
    new = mats[0] if len(mats) == 1 else None
    tex_node = new.node_tree.nodes.get("plane_tex") if new else None
    check(
        "one unlit material showing the new PNG",
        new is not None
        and MaterialRecords._is_unlit(new)
        and tex_node is not None
        and os.path.normcase(bpy.path.abspath(tex_node.image.filepath_raw))
        == os.path.normcase(path),
        f"{[m.name for m in mats]}",
    )
    check(
        "...its alpha blends and its texture is the base colour exporters read",
        new is not None
        and {e["name"]: e.get("alphaMode") for e in MaterialRecords.entries([plane])}.get(
            new.name
        )
        == "BLEND"
        and os.path.normcase(
            (MatManifest.build([plane])["materials"].get(new.name) or {}).get(
                "baseColor", ""
            )
        )
        == os.path.normcase(path),
        f"{MatManifest.build([plane])}",
    )
    check(
        "the shadow record is cleared with the last plane",
        ptk.SceneRecords.SHADOWS.read_text(DataNodes) is None,
    )
    # The FBX carries the PNG (through the export output's Principled BSDF).
    with ptk.TempArtifacts("btk_detach_fbx", policy="scoped") as fbx_tmp:
        fbx_path = os.path.join(fbx_tmp.dir_path(), "detached.fbx")
        bpy.ops.export_scene.fbx(filepath=fbx_path, path_mode="ABSOLUTE")
        with open(fbx_path, "rb") as fh:
            fbx_bytes = fh.read()
    check(
        "the FBX carries the detached plane's PNG",
        os.path.basename(path).encode() in fbx_bytes,
    )

    # An atlased plane is unpacked first, so its UVs span its own PNG.
    reset()
    c = cube("Box")
    other = cube("Crate", loc=(4, 0, 0))
    bpy.context.view_layer.update()
    rigs = ShadowRig.create_per_object(
        [c, other], [ShadowRig.DEFAULT_SOURCE_NAME], texture_res=32
    )
    box, crate = (r.shadow_plane for r in rigs)
    ShadowRig.pack_atlas([box, crate])
    result = ShadowRig.detach_planes([box])
    check(
        "an atlased plane detaches onto unit UVs",
        list(result) == ["Box_shadow"]
        and sorted(
            (round(float(lp.uv[0]), 6), round(float(lp.uv[1]), 6))
            for lp in box.data.uv_layers["UVMap"].data
        )
        == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)],
        f"{result}",
    )
    check(
        "...the other rig untouched",
        ShadowRig.find_shadow_planes() == [crate] and ShadowRig.plane_is_live(crate),
    )

    # A baked plane: its fade keys go with the fade, its transform keys stay.
    reset()
    c = cube("Box")
    bpy.context.view_layer.update()
    p = ShadowRig.create([c], light_pos=(5, 5, 10), texture_res=32).shadow_plane
    ShadowRig.bake_planes([p], start=1, end=3)
    ShadowRig.detach_planes([p])
    ad = p.animation_data
    paths = (
        {f.data_path for f in action_fcurves(ad.action)} if ad and ad.action else set()
    )
    check(
        "a baked plane detaches without its fade keys, its transform keys kept",
        '["opacity"]' not in paths and "location" in paths,
        f"{sorted(paths)}",
    )

    ShadowRig.delete_rigs(None, delete_textures=True)

    # ======================= INTENSITY AND GROUND HEIGHT =======================
    # Mirror of mayatk's ``TestIntensityAndGround``: ``set_intensity`` /
    # ``set_ground_height`` on a plane whatever drives it. A live rig's drivers
    # read both stamps; a plane they no longer drive -- baked to keys, or its
    # links broken on purpose -- carries its fade and its height itself, so
    # the change is carried into those: the fade rescaled (it already holds
    # the old intensity), the height moved.
    OPACITY_PATH = f'["{ShadowRig.OPACITY_ATTR}"]'

    def dial_rig(name="DialBox"):
        reset()
        box = cube(name)
        bpy.context.view_layer.update()
        built = ShadowRig.create([box], light_pos=(5, 5, 10), texture_res=32)
        bpy.context.view_layer.update()
        return box, built, built.shadow_plane

    def key_values(obj, data_path, index=0):
        ad = obj.animation_data
        fcs = action_fcurves(ad.action) if ad and ad.action else []
        fc = next(
            (f for f in fcs if f.data_path == data_path and f.array_index == index),
            None,
        )
        return [round(k.co[1], 5) for k in fc.keyframe_points] if fc else []

    def key(obj, data_path, pairs, index=-1):
        for frame, value in pairs:
            if data_path == "location":
                obj.location[index] = value
            else:
                obj[ShadowRig.OPACITY_ATTR] = value
            obj.keyframe_insert(data_path, index=index, frame=frame)

    # ---- a live rig takes the dial through its drivers ----
    _box, rig, plane = dial_rig()
    before = ShadowRig.viewport_fade(plane)
    changed = ShadowRig.set_intensity([plane], 0.5)
    bpy.context.view_layer.update()
    check("set_intensity returns the planes changed", changed == [plane], f"{changed}")
    check("...stamps shadowIntensity", approx(plane["shadowIntensity"], 0.5, 1e-6))
    check(
        "...and the live fade follows through the drivers",
        approx(ShadowRig.viewport_fade(plane), before * 0.5, 1e-4)
        and approx(float(plane[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6),
        f"{ShadowRig.viewport_fade(plane):.4f} vs {before * 0.5:.4f}",
    )
    check(
        "...and the record carries it",
        approx(ShadowRig.plane_record(plane)["intensity"], 0.5, 1e-6),
    )
    check(
        "an out-of-range intensity is clamped",
        ShadowRig.set_intensity([plane], 1.7) == [plane]
        and approx(plane["shadowIntensity"], 1.0, 1e-6),
    )

    # ---- a static fade is rescaled ----
    _box, rig, plane = dial_rig()
    cut_fade(plane, 0.8)
    ShadowRig.set_intensity([plane], 0.5)
    check(
        "a static fade is rescaled by new / old, the authored opacity untouched",
        approx(ShadowRig.viewport_fade(plane), 0.4, 1e-5)
        and approx(float(plane[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6),
        f"{ShadowRig.viewport_fade(plane)}, {plane[ShadowRig.OPACITY_ATTR]}",
    )
    ShadowRig.set_intensity([plane], 1.0)
    check(
        "...and back",
        approx(ShadowRig.viewport_fade(plane), 0.8, 1e-5),
        f"{ShadowRig.viewport_fade(plane)}",
    )

    # ---- a keyed fade keeps its shape ----
    # A version 2 bake's (its material follows the plane's opacity); keys on
    # any other plane's opacity are the artist's (AUTHORED FADE KEYS).
    _box, rig, plane = dial_rig()
    RigUtils.remove_driver(plane, OPACITY_PATH, None)
    as_v2_bake(rig)
    key(plane, OPACITY_PATH, ((1, 0.8), (10, 0.4)))
    ShadowRig.set_intensity([plane], 0.5)
    check(
        "a keyed fade is rescaled, its shape kept",
        key_values(plane, OPACITY_PATH) == [0.4, 0.2],
        f"{key_values(plane, OPACITY_PATH)}",
    )
    plane["shadowIntensity"] = 0.0
    ShadowRig.set_intensity([plane], 0.7)
    check(
        "...from a zero intensity the dial becomes the fade",
        key_values(plane, OPACITY_PATH) == [0.7, 0.7],
        f"{key_values(plane, OPACITY_PATH)}",
    )

    # ---- the ground ----
    _box, rig, plane = dial_rig()
    changed = ShadowRig.set_ground_height([plane], 2.0)
    bpy.context.view_layer.update()
    check(
        "a live rig lies on the new ground",
        changed == [plane]
        and approx(plane["groundHeight"], 2.0, 1e-6)
        and approx(
            ev(plane).matrix_world.translation.z, 2.0 + ground_lift(), 1e-4
        ),
        f"z {ev(plane).matrix_world.translation.z:.4f}",
    )
    check(
        "...and the record carries it",
        approx(ShadowRig.plane_record(plane)["ground"], 2.0, 1e-6),
    )

    _box, rig, plane = dial_rig()
    RigUtils.remove_driver(plane, "location", 2)
    plane.location[2] = 0.25
    ShadowRig.set_ground_height([plane], 1.5)
    # Absolute: a plane moved by hand has a stale stamp (the production plane
    # sat at 1.85 over a stamp of 0), so a difference would miss.
    check(
        "a static plane is laid on the ground",
        approx(plane.location[2], 1.5 + ground_lift(), 1e-5),
        f"{plane.location[2]}",
    )

    _box, rig, plane = dial_rig()
    RigUtils.remove_driver(plane, "location", 2)
    key(plane, "location", ((1, 0.0), (10, 1.0)), index=2)
    ShadowRig.set_ground_height([plane], -0.5)
    check(
        "keyed heights shift",
        key_values(plane, "location", 2) == [-0.5, 0.5],
        f"{key_values(plane, 'location', 2)}",
    )

    # ---- a baked plane: both dials carried into its keys ----
    _box, rig, plane = dial_rig()
    rig.bake(1, 3)
    heights = key_values(plane, "location", 2)
    held = ShadowRig.viewport_fade(plane)
    ShadowRig.set_ground_height([plane], 1.0)
    ShadowRig.set_intensity([plane], 0.5)
    check(
        "a baked plane's height keys shift",
        bool(heights)
        and all(
            approx(a, b + 1.0, 1e-4)
            for a, b in zip(key_values(plane, "location", 2), heights)
        ),
        f"{heights} -> {key_values(plane, 'location', 2)}",
    )
    # shadows v3: a bake keys no fade; it holds the viewport fade at the
    # intensity, which the dial rescales.
    check(
        "...and its held fade rescales",
        not key_values(plane, OPACITY_PATH)
        and approx(ShadowRig.viewport_fade(plane), held * 0.5, 1e-6)
        and approx(float(plane[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6),
        f"{held} -> {ShadowRig.viewport_fade(plane)}",
    )

    # ---- one undo step ----
    _box, rig, plane = dial_rig()
    plane_name = plane.name
    cut_fade(plane, 0.8)
    bpy.ops.ed.undo_push(message="baseline")
    ShadowRig.set_intensity([plane], 0.25)
    bpy.ops.ed.undo()
    plane = bpy.data.objects[plane_name]
    check(
        "set_intensity is one undo step",
        approx(ShadowRig.viewport_fade(plane), 0.8, 1e-5)
        and approx(plane["shadowIntensity"], 1.0, 1e-6),
        f"{ShadowRig.viewport_fade(plane)}, {plane['shadowIntensity']}",
    )

    # ---- a rig built on Ground Y and darkened: what the panel's two boxes build ----
    # (the boxes themselves: tentacle's test_shadow_rig_panel.py)
    reset()
    box = cube("PanelBox")
    bpy.context.view_layer.update()
    built = ShadowRig.create_for_sources(
        [box], [ShadowRig.DEFAULT_SOURCE_NAME], texture_res=32, ground_height=1.25
    )
    plane = built[0].shadow_plane
    ShadowRig.set_intensity([plane], 0.5)
    bpy.context.view_layer.update()
    check(
        "a new rig builds on its ground height and takes the intensity",
        approx(plane["shadowIntensity"], 0.5, 1e-6)
        and approx(plane["groundHeight"], 1.25, 1e-6)
        and approx(
            ev(plane).matrix_world.translation.z,
            1.25 + ground_lift(),
            1e-4,
        ),
        f"{plane.get('shadowIntensity')}",
    )
    check(
        "a target reaches its plane (what the boxes retune)",
        ShadowRig.planes_for_nodes([box]) == [plane],
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ======================= THE FADE NEVER SHIPS =======================
    # Mirror of mayatk's ``TestTheFadeNeverShips``. The plane's ``opacity`` is
    # the authored value and the preview fade lives on its material; measured
    # 2026-11-08 the mirror driver shipped the export frame's fade as the
    # plane's static ``opacity`` user property (0.379 on a Scene Exporter write).
    from blendertk.env_utils.fbx_utils import FbxUtils as _FadeFbx

    def _shipped_opacity(plane, objects, name):
        with ptk.TempArtifacts("btk_fade_ships", policy="scoped") as fade_tmp:
            path = os.path.join(fade_tmp.dir_path(), f"{name}.fbx")
            with _FadeFbx.export_prepared(_FadeFbx.export_context()) as snap:
                _FadeFbx.export(filepath=path, objects=objects, use_custom_props=True)
            values = dict(
                ptk.FbxFile.load(path).user_properties("opacity", named=True)
            )
        return values.get(plane.name), snap

    reset()
    box = cube("FadeBox")
    bpy.context.view_layer.update()
    rig = ShadowRig.create([box], light_pos=(5, 5, 10), texture_res=32)
    plane = rig.shadow_plane
    plane["shadowIntensity"] = 0.6
    plane.update_tag()
    bpy.context.view_layer.update()
    drawn = ShadowRig.viewport_fade(plane)
    shipped, _snap = _shipped_opacity(plane, [box, plane], "live")
    check(
        "a live plane ships its authored opacity, never the preview fade",
        shipped is not None and approx(float(shipped), 1.0, 1e-6) and drawn < 0.99,
        f"shipped {shipped}, drawn {drawn:.4f}",
    )

    # A rig built before the move: its plane's opacity mirrored the preview.
    nt = rig.material.node_tree
    fc = next(
        d for d in nt.animation_data.drivers
        if d.data_path == ShadowRig._MATERIAL_OPACITY_PATH
    )
    fc.driver.variables.remove(fc.driver.variables["op"])
    fc.driver.expression = fc.driver.expression[len("op*"):]
    mirror = plane.driver_add(f'["{ShadowRig.OPACITY_ATTR}"]')
    mirror.driver.type = "SCRIPTED"
    RigUtils.add_prop_var(
        mirror, "op", rig.material,
        f"node_tree.{ShadowRig._MATERIAL_OPACITY_PATH}", id_type="MATERIAL",
    )
    mirror.driver.expression = "op"
    RigUtils.refresh_drivers([plane, nt])
    bpy.context.view_layer.update()
    old = float(plane.evaluated_get(bpy.context.evaluated_depsgraph_get())[ShadowRig.OPACITY_ATTR])
    shipped, snap = _shipped_opacity(plane, [box, plane], "old")
    bpy.context.view_layer.update()
    told = [n for n in snap.noted.get("shadows", []) if plane.name in n]
    check(
        "a rig built before the move is moved over at export: its authored "
        "opacity ships, the preview stays on the material, told once",
        old < 0.99
        and drv(plane, f'["{ShadowRig.OPACITY_ATTR}"]', None) is None
        and shipped is not None and approx(float(shipped), 1.0, 1e-6)
        and approx(ShadowRig.viewport_fade(plane), drawn, 1e-4)
        and len(told) == 1,
        f"old {old:.4f}, shipped {shipped}, drawn {ShadowRig.viewport_fade(plane):.4f}, {snap.noted}",
    )
    check(
        "...and moving it again does nothing",
        ShadowRig.retire_preview_fade([plane]) == [],
    )
    # A rig built before the plane carried the prop: its drivers rebuilt read
    # one at 1, never a missing one (which a driver reads as 0: no shadow).
    del plane[ShadowRig.OPACITY_ATTR]
    ShadowRig.from_plane(plane).setup_drivers()
    bpy.context.view_layer.update()
    check(
        "a rig from before the opacity prop is given it at 1 and still draws",
        approx(float(plane.get(ShadowRig.OPACITY_ATTR, -1.0)), 1.0, 1e-6)
        and approx(ShadowRig.viewport_fade(plane), drawn, 1e-4),
        f"{plane.get(ShadowRig.OPACITY_ATTR)}, {ShadowRig.viewport_fade(plane):.4f} vs {drawn:.4f}",
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    # ======================= AUTHORED FADE KEYS =======================
    # Mirror of mayatk's ``TestAuthoredFadeKeys``. Bug: an artist's keyed
    # ``opacity`` or visibility on a shadow plane was taken for a bake's --
    # Unbake and Set Source dropped the plane's whole action, every export
    # deleted a baked plane's keyed opacity as a version 2 bake's fade, and
    # Set Intensity rescaled it. A v2 bake is a plane whose material follows
    # its opacity; keys on any other are authored and stay. Added: 2026-11-08.
    import blendertk as _btk
    from unittest import mock as _mock
    from blendertk.env_utils.fbx_utils import FbxUtils as _KeyFbx

    _OP = f'["{ShadowRig.OPACITY_ATTR}"]'
    _AUTHORED = {
        _OP: [1.0, 0.25, 0.75],
        "hide_viewport": [0.0, 1.0, 0.0],
        "hide_render": [0.0, 1.0, 0.0],
    }

    def key_authored(plane):
        for (f, v), h in zip(((1, 1.0), (2, 0.25), (3, 0.75)), (False, True, False)):
            plane[ShadowRig.OPACITY_ATTR] = v
            plane.keyframe_insert(_OP, frame=f)
            plane.hide_viewport = plane.hide_render = h
            plane.keyframe_insert("hide_viewport", frame=f)
            plane.keyframe_insert("hide_render", frame=f)

    def authored(plane):
        return {
            f.data_path: [round(k.co[1], 5) for k in f.keyframe_points]
            for f in _btk.AnimUtils.get_fcurves([plane])
            if f.data_path in _AUTHORED
        }

    def key_rig(name, loc=(0, 0, 0)):
        box = cube(name, loc)
        bpy.context.view_layer.update()
        return ShadowRig.create([box], light_pos=(5, 5, 10), texture_res=32)

    reset()
    rig = key_rig("KeyBox")
    p = rig.shadow_plane
    rig.bake(1, 3)
    key_authored(p)
    ShadowRig.unbake_planes([p])
    check(
        "unbake keeps an artist's opacity and visibility keys",
        ShadowRig.plane_is_live(p) and authored(p) == _AUTHORED,
        f"{authored(p)}",
    )
    rig.bake(1, 3)
    rig.set_source("shadow_source", size=32)
    check(
        "set_source keeps them",
        ShadowRig.plane_is_live(p) and authored(p) == _AUTHORED,
        f"{authored(p)}",
    )
    rig.bake(1, 3)
    with _KeyFbx.export_prepared(_KeyFbx.export_context()):
        pass
    check(
        "an export keeps a baked plane's authored keys",
        authored(p) == _AUTHORED and ShadowRig.retire_v2_fade([p]) == [],
        f"{authored(p)}",
    )
    ShadowRig.unbake_planes([p])
    ShadowRig.set_intensity([p], 0.5)
    check("set_intensity leaves them", authored(p) == _AUTHORED, f"{authored(p)}")

    reset()
    rig = key_rig("V2Box")
    p = rig.shadow_plane
    rig.bake(1, 3)
    as_v2_bake(rig)
    for f, v in ((1, 0.6), (2, 0.0), (3, 0.4)):
        p[ShadowRig.OPACITY_ATTR] = v
        p.keyframe_insert(_OP, frame=f)
    ShadowRig.unbake_planes([p])
    check(
        "unbake still clears a v2 bake's fade keys, its opacity authored again",
        _OP not in authored(p) and approx(float(p[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6),
        f"{authored(p)}, {p[ShadowRig.OPACITY_ATTR]}",
    )

    # Bug: a rig built before the fade moved, baked: the bake dropped the
    # mirror driver and left the plane's opacity at the preview's last value
    # (shipped as authored), and Unbake composed the fade over it.
    reset()
    rig = key_rig("OldBox")
    p = rig.shadow_plane
    p["shadowIntensity"] = 0.6
    p.update_tag()
    as_pre_move(rig)
    rig.bake(1, 3)
    bpy.context.view_layer.update()
    _baked_op = float(p[ShadowRig.OPACITY_ATTR])
    _baked_fade = ShadowRig.viewport_fade(p)
    ShadowRig.unbake_planes([p])
    bpy.context.view_layer.update()
    check(
        "a rig built before the move bakes and unbakes over an authored opacity of 1",
        approx(_baked_op, 1.0, 1e-6)
        and approx(_baked_fade, 0.6, 1e-5)
        and approx(float(p[ShadowRig.OPACITY_ATTR]), 1.0, 1e-6),
        f"baked opacity {_baked_op}, fade {_baked_fade}, unbaked {p[ShadowRig.OPACITY_ATTR]}",
    )

    # Bug: the export stages ran on every plane in the file, so a selection
    # export retired planes it did not ship.
    reset()
    near, far = key_rig("NearBox"), key_rig("FarBox", (6, 0, 0))
    for r in (near, far):
        r.bake(1, 3)
        as_v2_bake(r)
        for f, v in ((1, 0.6), (2, 0.0), (3, 0.4)):
            r.shadow_plane[ShadowRig.OPACITY_ATTR] = v
            r.shadow_plane.keyframe_insert(_OP, frame=f)
    with _KeyFbx.export_prepared(_KeyFbx.export_context(scope=[near.group])):
        pass
    check(
        "a scoped export retires only the v2 planes it ships",
        _OP not in authored(near.shadow_plane) and _OP in authored(far.shadow_plane),
        f"{authored(near.shadow_plane)} / {authored(far.shadow_plane)}",
    )
    reset()
    near, far = key_rig("NearBox"), key_rig("FarBox", (6, 0, 0))
    for r in (near, far):
        as_pre_move(r)
    with _KeyFbx.export_prepared(_KeyFbx.export_context(scope=[near.group])) as _snap:
        pass
    _told = [n for n in _snap.noted.get("shadows", []) if near.shadow_plane.name in n]
    check(
        "...and moves only the pre-move live planes it ships, told once",
        drv(near.shadow_plane, _OP, None) is None
        and drv(far.shadow_plane, _OP, None) is not None
        and len(_told) == 1
        and "preview fade" in _told[0],
        f"{_snap.noted}",
    )

    # Regression: create() bakes every rig's horizon map inside its rollback,
    # so a failed bake aborted a Projected rig. It warns and builds; a Horizon
    # rig, which draws the map, still fails and rolls back.
    reset()
    _fail_box = cube("FailBox")
    bpy.context.view_layer.update()
    with _mock.patch.object(ShadowRig, "bake_horizon", side_effect=ValueError("no mesh")):
        try:
            _built = ShadowRig.create([_fail_box], source_name="fail_source", texture_res=32)
        except ValueError as _err:
            _built = _err
        try:
            ShadowRig.create(
                [_fail_box], source_name="fail_source2", texture_res=32, rig_type="horizon"
            )
            _horizon_raised = False
        except ValueError:
            _horizon_raised = True
    check(
        "a failed horizon bake warns and builds a Projected rig; a Horizon rig fails",
        isinstance(_built, ShadowRig)
        and _horizon_raised
        and len(ShadowRig.find_shadow_planes()) == 1,
        f"{_built!r}, horizon raised {_horizon_raised}, "
        f"{[o.name for o in ShadowRig.find_shadow_planes()]}",
    )
    ShadowRig.delete_rigs(None, delete_textures=True)

    reset()
    check(
        "refresh clears the channel with no shadow planes",
        ShadowRig.refresh_export_metadata() is None
        and ptk.SceneRecords.SHADOWS.read_text(DataNodes) is None,
    )
    try:
        ShadowRig.create([])
        check("rejects empty target list", False)
    except ValueError:
        check("rejects empty target list", True)

except Exception as e:
    traceback.print_exc()
    check("test harness raised", False, repr(e))

passed = sum(1 for ln in lines if ln.startswith("OK"))
for ln in lines:
    print(ln)
result = "PASS" if all(ln.startswith("OK") for ln in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
