# !/usr/bin/python
# coding=utf-8
"""Defects in Blender's own readers and writers that blendertk corrects, each with
the probe that retires it.

ONE home, so "what do we patch, and does it still need patching?" is a file to
read rather than a search for ``setattr``. Every entry is a
:class:`pythontk.UpstreamPatch`: the target, the finding that justifies it, the
replacement (a **stand-in**, for a compiled reader, names the code of ours that
fills the gap instead), and a probe that reproduces the defect against the STOCK
code. ``test_fbx_utils`` sweeps them and asserts each is still needed, so the release
that fixes one upstream makes that test fail and name the patch to delete.

Nothing here is applied at import. A patch is a ``with`` block at the one call
site that needs it (:meth:`blendertk.FbxUtils.export`), so a caller that
never asked for the correction never gets it, and a traceback through the
patched frame comes from a module whose source is right here.
"""

import contextlib
from types import SimpleNamespace

import pythontk as ptk

__all__ = [
    "FBX_NODES",
    "FBX_OPACITY",
    "ORTHO_WRITTEN",
    "PROPERTY_REPRS",
    "PUNCTUAL_SPEC",
    "SKIN_METHODS",
    "TURNED_PARENTS",
    "USD_COVERAGE",
]


FBX_NODES = ptk.UpstreamPatch(
    name="wm.fbx_import: where a node stands and how it moves is read in part",
    target="bpy:ops.wm.fbx_import",
    reason=(
        "It reads an FBX's meshes, skins, shapes and materials well and its nodes "
        "in part (measured on 5.1.2): keys land on every channel of an object at "
        "once, straight between them, so an ease, a step, a weighted tangent and a "
        "repeat are lost; a joint that slides is held to its parent's end; a "
        "skeleton bound at another size, and what a joint that sets its parent's "
        "scale aside holds, stand elsewhere; an orthographic camera is as many meters "
        "wide as its zoom, which counts views 30 units wide. It is compiled, so nothing is "
        "replaced: FbxUtils.import_fbx has it read a copy that states no place and "
        "no motion (ptk.FbxMedia.plain_copy), and lands both from the file. Delete "
        "that call, _fbx_landing and this entry when what it draws is where the "
        "file says."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (FBX)",
)


class _FbxSheet:
    """An FBX built by hand, in centimeters and Y up, for what Blender's own writer
    never states. A fixture, not surface: the probes below and ``test_fbx_landing``
    read and measure the files it writes."""

    #: ``KeyAttrFlags``: a straight span, a step, one that takes the next key's
    #: value, and an ease whose tangents the key holds.
    LINE, STEP, STEP_AHEAD, EASE = 0x4, 0x2, 0x102, 0x408

    def __init__(self, fps: float = 30.0, creator: str = "fixture"):
        self.fps, self.creator = fps, creator
        self.objects, self.links = ptk.FbxNode("Objects"), ptk.FbxNode("Connections")
        self.ids, self.points, self.weights = {}, {}, {}
        self._last, self._layers = 1000, {}

    def add(self, record: str, name: str, kind: str = "", under=0, prop=None, rows=None):
        """One object of the file, linked *under* another; ``(its id, its record)``."""
        self._last += 1
        long = ptk.FbxWriter.i64
        label = {"AnimationCurveNode": "AnimCurveNode", "AnimationCurve": "AnimCurve"}.get(record, record)
        label = {"AnimationStack": "AnimStack", "AnimationLayer": "AnimLayer"}.get(record, label)
        held = self.objects.add(record, long(self._last), f"{name}\x00\x01{label}", kind)
        stated = held.add("Properties70") if rows else None
        for key, value in (rows or {}).items():
            if isinstance(value, tuple):
                stated.p(key, *((key, "", "A") if key.startswith("Lcl") else ("Vector3D", "Vector", "")), *value)
            elif isinstance(value, float):
                stated.p(key, "Number", "", "A", value)
            else:
                stated.p(key, "enum", "", "", value)
        if under is not None:
            link = self.links.add("C", "OP" if prop else "OO", long(self._last), long(under))
            link.props += [prop] if prop else []
        return self._last, held

    def node(self, name: str, kind: str = "Null", under: int = 0, attribute=None, **rows) -> int:
        """A node, its settings by their names in the file (``Lcl_Translation``)."""
        rows = {key.replace("_", " "): value for key, value in rows.items()}
        uid, _held = self.add("Model", name, kind, under, rows={"RotationActive": 1, **rows})
        self.ids[name] = uid
        if kind != "Mesh":
            self.add("NodeAttribute", name, kind, uid, rows=attribute or {"Size": 100.0})
        return uid

    def mesh(self, name: str, under: int = 0, at=((0.0, 0.0, 0.0),), **rows) -> int:
        """A node that draws one small square at each place of *at*."""
        uid, points, faces = self.node(name, "Mesh", under, **rows), [], []
        for x, y, z in at:
            first = len(points)
            points += [(x, y, z), (x + 2.0, y, z), (x + 2.0, y, z + 1.0), (x, y, z + 1.0)]
            faces += [first, first + 1, first + 2, -first - 4]
        _id, held = self.add("Geometry", name, "Mesh", uid)
        held.add("Vertices", ptk.FbxWriter.array("d", [v for point in points for v in point]))
        held.add("PolygonVertexIndex", ptk.FbxWriter.array("i", faces))
        self.points[uid] = points
        return uid

    def skin(self, mesh: int, joints, places) -> None:
        """Bind *mesh*'s squares, one to each of *joints*, at *places* (``{node: where
        it stood then, as a matrix}``)."""
        import numpy as np

        array = ptk.FbxWriter.array
        skin, _held = self.add("Deformer", "", "Skin", self._last)
        for i, joint in enumerate(joints):
            _id, held = self.add("Deformer", "", "Cluster", skin)
            held.add("Indexes", array("i", range(4 * i, 4 * i + 4)))
            held.add("Weights", array("d", [1.0] * 4))
            held.add("Transform", array("d", (np.linalg.inv(places[joint]) @ places[mesh]).T.ravel().tolist()))
            held.add("TransformLink", array("d", places[joint].T.ravel().tolist()))
            self.links.add("C", "OO", ptk.FbxWriter.i64(joint), ptk.FbxWriter.i64(_id))
        self.weights[mesh] = list(joints)

    def key(self, node: int, prop: str, axis: str, rows, flag: int = LINE, held=(0.0,) * 4, ends=(), take="Take 001") -> None:
        """Key one channel: *rows* of ``(frame, value)``, each key's *flag* and four
        tangent numbers, and how it repeats before and after (*ends*, the file's letters)."""
        long, array, second = ptk.FbxWriter.i64, ptk.FbxWriter.array, ptk.FbxWriter.TICKS_PER_SECOND
        if take not in self._layers:
            stack, _held = self.add("AnimationStack", take)
            self._layers[take], _held = self.add("AnimationLayer", "BaseLayer", under=stack)
        driver, _held = self.add("AnimationCurveNode", "T", under=self._layers[take])
        self.links.add("C", "OP", long(driver), long(node), prop)
        _id, curve = self.add("AnimationCurve", "", under=driver, prop=f"d|{axis}")
        curve.add("KeyVer", 4009)
        curve.add("KeyTime", array("l", [round(frame * second / self.fps) for frame, _v in rows]))
        curve.add("KeyValueFloat", array("f", [value for _f, value in rows]))
        curve.add("KeyAttrFlags", array("i", [flag]))
        curve.add("KeyAttrDataFloat", array("f", held))
        curve.add("KeyAttrRefCount", array("i", [len(rows)]))
        for side, letter in zip(("Pre-Extrapolation", "Post-Extrapolation"), ends):
            curve.add(side).add("Type", letter)

    def write(self, path: str) -> str:
        """The file at *path*."""
        settings = ptk.FbxNode("GlobalSettings")
        held = settings.add("Properties70")
        for name, value in (("UpAxis", 1), ("UpAxisSign", 1), ("FrontAxis", 2), ("FrontAxisSign", 1),
                            ("CoordAxis", 0), ("CoordAxisSign", 1), ("TimeMode", 14)):  # fmt: skip
            held.p(name, "int", "Integer", "", value)
        held.p("UnitScaleFactor", "double", "Number", "", 1.0)
        held.p("CustomFrameRate", "double", "Number", "", float(self.fps))
        return ptk.FbxWriter.write(
            path, [*ptk.FbxWriter.header_records(self.creator), settings, self.objects, self.links]
        )

    def misses(self, nodes, made, frames, take: str = "Take 001") -> dict:
        """How far, in meters, each mesh of the file draws from where the file puts it,
        at the worst of its points and *frames*: *nodes* its ``ptk.FbxNodes``, *made*
        the objects an import created."""
        import bpy
        import numpy as np

        from blendertk.core_utils._core_utils import CoreUtils

        curves, scene, worst = nodes.curves(take), bpy.context.scene, {}
        drawn = {obj.name.split(".")[0]: obj for obj in made if obj.type == "MESH"}
        for frame in frames:
            tick = round(frame * nodes.ticks / self.fps)
            places, sizes = {}, {}

            def place(uid):
                if uid not in places:
                    held = nodes.sampled(uid, curves.get(uid, {}), [tick])
                    here, above = nodes.local(uid, held)[0], nodes.nodes[uid].parent
                    sizes[uid] = held["Lcl Scaling"][0]
                    places[uid] = here if above is None else place(above) @ here
                    if above is not None and nodes.nodes[uid].keeps_size:
                        places[uid][:3, :3] = place(above)[:3, :3] / sizes[above] @ here[:3, :3]
                return places[uid]

            scene.frame_set(frame)
            graph = CoreUtils._evaluated_depsgraph()
            for uid, points in self.points.items():
                points = np.hstack([np.array(points), np.ones((len(points), 1))])
                offset = nodes.offset(uid)
                if uid in self.weights:
                    stated = np.vstack([
                        points[4 * i : 4 * i + 4] @ (place(joint) @ np.linalg.inv(nodes.binds[joint]) @ nodes.skins[uid]).T
                        for i, joint in enumerate(self.weights[uid])
                    ])  # fmt: skip
                else:
                    stated = points @ (place(uid) if offset is None else place(uid) @ offset).T
                obj = drawn[nodes.nodes[uid].name].evaluated_get(graph)
                held = obj.to_mesh()
                got = np.array([obj.matrix_world @ v.co for v in held.vertices])
                obj.to_mesh_clear()
                miss = float(np.linalg.norm(got - (stated @ nodes.upright.T)[:, :3], axis=1).max())
                worst[nodes.nodes[uid].name] = max(worst.get(nodes.nodes[uid].name, 0.0), miss)
        return worst


def _played_sheet() -> "_FbxSheet":
    """Everything :data:`FBX_NODES` names, one mesh to each: ``turned`` about pivots in
    an order of its own, each axis on its own keys; ``stepped``, its third axis
    weighted and repeating; ``held`` by a frozen locator; ``skin`` on a chain bound
    before its group grew, whose second joint sets the first's scale aside and slides."""
    import struct

    import numpy as np

    sheet, moved = _FbxSheet(), lambda *by: ptk.FbxNodes.moved(by)[0]
    turned = sheet.mesh(
        "turned", RotationPivot=(10.0, 0.0, 0.0), RotationOffset=(0.0, 2.0, 0.0), ScalingPivot=(10.0, 0.0, 0.0),
        PreRotation=(0.0, 0.0, 30.0), RotationOrder=4, Lcl_Translation=(0.0, 20.0, 0.0),
    )  # fmt: skip
    sheet.key(turned, "Lcl Rotation", "X", ((1, 0.0), (20, 70.0), (40, 10.0)), sheet.EASE)
    sheet.key(turned, "Lcl Rotation", "Z", ((5, 0.0), (30, -400.0)))
    stepped = sheet.mesh("stepped")
    sheet.key(stepped, "Lcl Translation", "X", ((1, 0.0), (10, 50.0), (20, 10.0)), sheet.STEP)
    sheet.key(stepped, "Lcl Translation", "Y", ((1, 0.0), (15, 30.0), (40, 5.0)), sheet.STEP_AHEAD)
    quarters = struct.unpack("<f", struct.pack("<HH", 2500, 2500))[0]
    sheet.key(
        stepped, "Lcl Translation", "Z", ((10, 0.0), (15, 6.0), (20, 4.0)),
        sheet.EASE | 0x03000000, (30.0, -15.0, quarters, 0.0), ends="RA",
    )  # fmt: skip
    frozen = sheet.node("frozen", GeometricTranslation=(100.0, 0.0, 0.0), Lcl_Translation=(0.0, 0.0, 50.0))
    sheet.mesh("held", frozen, Lcl_Translation=(1.0, 2.0, 3.0))
    grown = sheet.node("grown", Lcl_Translation=(30.0, 0.0, 0.0), Lcl_Scaling=(2.0, 2.0, 2.0))
    upper = sheet.node("upper", "LimbNode", grown, Lcl_Translation=(0.0, 5.0, 0.0))
    lower = sheet.node("lower", "LimbNode", upper, Lcl_Translation=(0.0, 10.0, 0.0), InheritType=2)
    tip = sheet.node("tip", "LimbNode", lower, Lcl_Translation=(0.0, 10.0, 0.0))
    skin = sheet.mesh("skin", at=((30.0, 5.0, 0.0), (30.0, 15.0, 0.0), (30.0, 25.0, 0.0)))
    sheet.skin(
        skin,
        (upper, lower, tip),
        {skin: np.eye(4), upper: moved(30, 5, 0), lower: moved(30, 15, 0), tip: moved(30, 25, 0)},
    )
    sheet.key(upper, "Lcl Scaling", "Y", ((1, 1.0), (30, 1.8)), sheet.EASE)
    sheet.key(lower, "Lcl Translation", "Y", ((10, 10.0), (40, 16.0)))
    sheet.key(lower, "Lcl Rotation", "Z", ((1, 0.0), (40, 60.0)))
    return sheet


#: Frames of :func:`_played_sheet` on its keys, between them, and past them.
_SHEET_FRAMES = (1, 8, 12, 17, 20, 33, 52)


@FBX_NODES.detects
def _nodes_still_read_in_part() -> bool:
    """Whether what the STOCK importer makes of that file is drawn 0.1 mm or more
    from where the file says."""
    import os
    import tempfile

    sheet = _played_sheet()
    with tempfile.TemporaryDirectory() as folder:
        path = sheet.write(os.path.join(folder, "played.fbx"))
        with _stock_import(path) as made:
            return max(sheet.misses(ptk.FbxNodes.load(path), made, _SHEET_FRAMES).values()) > 1e-4


@contextlib.contextmanager
def _stock_import(path: str):
    """What Blender's importer alone makes of the file at *path*, and the scene as it
    was after."""
    import bpy

    from blendertk.env_utils._fbx_landing import _FbxLanding

    render, scene = bpy.context.scene.render, bpy.context.scene
    clock = (render.fps, render.fps_base, scene.frame_start, scene.frame_end, scene.frame_current)
    kinds = ("objects", "meshes", "armatures", "cameras", "lights", "materials", "images", "actions")
    kept = {kind: set(getattr(bpy.data, kind)) for kind in kinds}
    try:
        yield _FbxLanding.read(path)
    finally:
        bpy.data.batch_remove([d for kind in kinds for d in getattr(bpy.data, kind) if d not in kept[kind]])
        render.fps, render.fps_base, scene.frame_start, scene.frame_end = clock[:4]
        scene.frame_set(clock[4])


FBX_OPACITY = ptk.UpstreamPatch(
    name="wm.fbx_import: a plain material's opacity is not read",
    target="bpy:ops.wm.fbx_import",
    reason=(
        "A Lambert, Phong or Blinn that is clear by a number and not by a map comes "
        "in solid (measured on 5.1.2); a Standard Surface's, and a map's, are read. "
        "It is compiled, so nothing is replaced: _FbxLanding._stand_opacity gives each "
        "its own off ptk.FbxNodes.opacities. Delete the two and this entry when it is "
        "read."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (FBX)",
)


def _clear_sheet() -> "_FbxSheet":
    """A Phong 0.4 opaque by its two rows alone, ``stated`` 0.4 opaque by its one
    number, and a ``solid`` one, a mesh to each."""
    sheet = _FbxSheet()
    for name, rows in (
        ("clear", {"TransparentColor": (1.0, 1.0, 1.0), "TransparencyFactor": 0.6}),
        ("stated", {"TransparentColor": (0.6, 0.6, 0.6), "TransparencyFactor": 1.0, "Opacity": 0.4}),
        ("solid", {"TransparentColor": (0.0, 0.0, 0.0), "TransparencyFactor": 1.0}),
    ):
        mesh = sheet.mesh(name)
        _uid, held = sheet.add("Material", name, under=mesh, rows=rows)
        held.add("ShadingModel", "phong")
    return sheet


@FBX_OPACITY.detects
def _opacity_still_unread() -> bool:
    """Whether the STOCK importer still reads that Phong as solid."""
    import os
    import tempfile

    from blendertk.mat_utils._mat_utils import MatUtils

    with tempfile.TemporaryDirectory() as folder:
        with _stock_import(_clear_sheet().write(os.path.join(folder, "clear.fbx"))) as made:
            card = next(o for o in made if o.name.startswith("clear"))
            return MatUtils._principled_node(card.material_slots[0].material).inputs["Alpha"].default_value > 0.9


USD_COVERAGE = ptk.UpstreamPatch(
    name="wm.usd_import: a surface's opacityMode is not read",
    target="bpy:types",
    reason=(
        "An opacity that is a value, or a map of its own, becomes Transmission "
        "Weight whatever the surface says it is. UsdPreviewSurface's opacityMode "
        "tells glass ('transparent', its default) from coverage ('presence': a "
        "fading object, a soft shadow, glTF's alpha), which is Blender's Alpha. "
        "The importer is compiled, so nothing is replaced: UsdUtils.import_usd "
        "runs a hook of its own (_UsdUtilsInternal._show_coverage). Delete the two "
        "and this entry when it is read."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (USD)",
)


def _opacity_layer(folder: str) -> str:
    """A layer in *folder* of three cards, named for their surfaces' opacity: ``even``
    (a coverage of 0.3), ``soft`` (a coverage map of its own) and ``glass`` (0.3, as USD
    reads one by default).

    Shared by the probe below and by ``test_usd`` (internal: a fixture, not surface),
    so both measure one file.
    """
    import os

    from pxr import Sdf, Usd, UsdGeom, UsdShade

    image = ptk.ImgUtils.create_image("L", (4, 4), 64)
    image.save(os.path.join(folder, "soft_opacity.png"))
    path = os.path.join(folder, "opacities.usda")
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/cards").GetPrim())
    for name, mode in (("even", "presence"), ("soft", "presence"), ("glass", None)):
        card = UsdGeom.Mesh.Define(stage, f"/cards/{name}")
        card.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
        card.CreateFaceVertexCountsAttr([3])
        card.CreateFaceVertexIndicesAttr([0, 1, 2])
        material = UsdShade.Material.Define(stage, f"/mtl/{name}")
        surface = UsdShade.Shader.Define(stage, f"/mtl/{name}/surface")
        surface.CreateIdAttr("UsdPreviewSurface")
        opacity = surface.CreateInput("opacity", Sdf.ValueTypeNames.Float)
        if mode:
            surface.CreateInput("opacityMode", Sdf.ValueTypeNames.Token).Set(mode)
        if name == "soft":
            image = UsdShade.Shader.Define(stage, f"/mtl/{name}/image")
            image.CreateIdAttr("UsdUVTexture")
            image.CreateInput("file", Sdf.ValueTypeNames.Asset).Set("./soft_opacity.png")
            image.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("raw")
            opacity.ConnectToSource(image.CreateOutput("r", Sdf.ValueTypeNames.Float))
        else:
            opacity.Set(0.3)
        output = surface.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        material.CreateSurfaceOutput().ConnectToSource(output)
        UsdShade.MaterialBindingAPI.Apply(card.GetPrim()).Bind(material)
    stage.GetRootLayer().Export(path)
    return path


@USD_COVERAGE.detects
def _coverage_still_glass() -> bool:
    """Whether the STOCK importer still reads a coverage of 0.3 as glass."""
    import tempfile

    import bpy

    kept = set(bpy.data.objects) | set(bpy.data.meshes) | set(bpy.data.materials) | set(bpy.data.images)
    with tempfile.TemporaryDirectory() as folder:
        bpy.ops.wm.usd_import(filepath=_opacity_layer(folder))
    card = next(o for o in bpy.data.objects if o not in kept and o.name.startswith("even"))
    surface = next(n for n in card.data.materials[0].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    still = surface.inputs["Alpha"].default_value == 1.0
    bpy.data.batch_remove(
        [d for held in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images) for d in held if d not in kept]
    )
    return still


TURNED_PARENTS = ptk.UpstreamPatch(
    name="io_scene_fbx: what hangs under a light or a camera is turned with it",
    target="io_scene_fbx.fbx_utils:ObjectWrapper.fbx_object_matrix",
    reason=(
        "FBX shines a light along its node's -Y and points a camera along its +X, "
        "so fbx_object_matrix turns a LIGHT's local matrix by MAT_CONVERT_LIGHT and "
        "a CAMERA's by MAT_CONVERT_CAMERA, and hands what hangs under it none of "
        "the inverse: each child is written in its parent's Blender frame under a "
        "parent the file turns 90 degrees. Blender's own importer takes the turn "
        "back off a light's or a camera's children (find_correction_matrix's "
        "parent_correction_inv). Measured: a mesh under a spot stood 0.9 m off, "
        "turned about the light's X axis, its keys too; the GLB Blender writes "
        "itself is right."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@TURNED_PARENTS.replaces
def _fbx_object_matrix(original, self, scene_data, rest=False, local_space=False, global_space=False):
    """Take a light's or a camera's turn back off what hangs under it, so the
    child stands in the file where the scene has it.

    Only an object written in its parent's frame is turned back: one written in
    world space (its parent not shipped, a mesh skinned to an armature, a
    world-space ask) or in its own (``local_space``, the writer's step back out
    of a parent's frame) is upstream's alone. Every frame the writer keys reads
    its matrix here, so the keys are turned back too.
    """
    from io_scene_fbx.fbx_utils import MAT_CONVERT_CAMERA, MAT_CONVERT_LIGHT

    matrix = original(self, scene_data, rest, local_space, global_space)
    parent = self.parent
    if (
        local_space
        or global_space
        or self.parented_to_armature
        or not parent
        or self._tag not in {"OB", "DP"}
        or parent._tag not in {"OB", "DP"}
        or parent not in scene_data.objects
        or (self._tag == "OB" and self.bdata.parent_type != "OBJECT")
    ):
        return matrix
    turn = {"LIGHT": MAT_CONVERT_LIGHT, "CAMERA": MAT_CONVERT_CAMERA}.get(parent.bdata.type)
    return turn.inverted() @ matrix if turn else matrix


def _beam_child() -> tuple:
    """Where the FBX writer states an empty 1 m down a spot's beam: its ``Lcl
    Translation``, in the spot's FBX frame. FBX's spot shines along its node's
    -Y, so the file is right when this is ``(0, -1, 0)``.

    Written by ``export_scene.fbx`` as it stands (the stock writer, or the
    replacement inside :meth:`~pythontk.UpstreamPatch.applied`) from a scene of
    its own, removed after. Shared by the probe below and by ``test_fbx_utils``
    (internal: a fixture, not surface), so both measure one file.
    """
    import os
    import tempfile

    import bpy

    scene = bpy.data.scenes.new("beam_child")
    light = bpy.data.lights.new("beam", "SPOT")
    spot = bpy.data.objects.new("beam", light)
    child = bpy.data.objects.new("beam_child", None)
    try:
        for obj in (spot, child):
            scene.collection.objects.link(obj)
        spot.location, spot.rotation_euler = (1.0, 2.0, 3.0), (0.3, 0.2, 0.5)
        child.parent, child.location = spot, (0.0, 0.0, -1.0)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "beam.fbx")
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                bpy.ops.export_scene.fbx(filepath=path, bake_anim=False)
            fbx = ptk.FbxFile.load(path, raw_payloads=False)
            model = next(r for r in fbx.iter_objects() if r["name"] == "Model" and fbx.object_name(r) == child.name)
            return next(
                tuple(row["props"][4:7])
                for block in model["children"]
                if block["name"] == "Properties70"
                for row in block["children"]
                if row["props"][0] == b"Lcl Translation"
            )
    finally:
        bpy.data.objects.remove(child)
        bpy.data.objects.remove(spot)
        bpy.data.lights.remove(light)
        bpy.data.scenes.remove(scene)


@TURNED_PARENTS.detects
def _children_still_turned() -> bool:
    """Whether the STOCK writer still states a spot's child in the spot's
    Blender frame: 1 m down its beam written as (0, 0, -1), not (0, -1, 0)."""
    return max(abs(a - b) for a, b in zip(_beam_child(), (0.0, -1.0, 0.0))) > 1e-4


PROPERTY_REPRS = ptk.UpstreamPatch(
    name="io_scene_fbx: a custom property FBX cannot hold is written as Python's repr",
    target="io_scene_fbx.export_fbx_bin:fbx_data_element_custom_properties",
    reason=(
        "Its last branch writes str(value) for a value that is no string, number "
        "or array: a group or an ID pointer goes out as text like '<bpy id prop: "
        "owner=\"OBrig\", name=\"parts\", address=0x...>', a memory address that "
        "changes every run and that no reader can use. Blender's importer reads it "
        "back as a string where the scene held a group: an articulated rig's "
        "delivery carried its part pointers so, and its re-import's rebuild raised "
        "AttributeError on the text (measured on 5.1.2)."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@PROPERTY_REPRS.replaces
def _custom_properties(original, props, bid) -> None:
    """Write *bid*'s custom properties as upstream does, less those it would write
    as a repr: a group, an ID pointer, an empty array."""
    held = [
        (key, value)
        for key, value in bid.items()
        if isinstance(value, (str, int, float))
        or getattr(value, "to_list", lambda: None)()
    ]
    return original(props, SimpleNamespace(items=lambda: held, bl_rna=bid.bl_rna))


def _written_properties() -> list:
    """The names of the custom properties the FBX writer states for an object
    holding a string, a group and an ID pointer, as it stands (the stock writer,
    or the replacement inside :meth:`~pythontk.UpstreamPatch.applied`).

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture, not
    surface), so both measure one object.
    """
    import bpy
    from io_scene_fbx import export_fbx_bin as writer
    from io_scene_fbx.fbx_utils import elem_properties

    obj = bpy.data.objects.new("written_properties", None)
    try:
        obj["text"] = "kept"
        obj["group"] = {"count": 1}
        obj["pointer"] = obj
        props = elem_properties(None)
        writer.fbx_data_element_custom_properties(props, obj)
        return [bytes(p.props[0][4:]).decode() for p in props.elems]  # after its length
    finally:
        bpy.data.objects.remove(obj)


@PROPERTY_REPRS.detects
def _reprs_still_written() -> bool:
    """Whether the STOCK writer still writes a group or an ID pointer as text."""
    written = _written_properties()
    return "group" in written or "pointer" in written


SKIN_METHODS = ptk.UpstreamPatch(
    name="io_scene_fbx: a skin is written without the method it deforms by",
    target="io_scene_fbx.export_fbx_bin:fbx_data_armature_elements",
    reason=(
        "It writes each Skin deformer's version and accuracy and no SkinningType, "
        "so a mesh whose Armature modifier preserves volume (dual quaternion) is "
        "read as a linear skin by every application: 1.5 cm off at a 150 degree "
        "twist in Maya, the skin's method itself unset (measured on 5.1.2). Maya's "
        "writer states it on every skin, and Blender's importer reads none "
        "(FbxUtils._land_skinning does)."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@SKIN_METHODS.replaces
def _write_skin_methods(original, root, arm_obj, scene_data) -> None:
    """Write the armature's deformers as upstream does, then state on each skin
    the method its mesh's Armature modifier deforms by."""
    from io_scene_fbx.fbx_utils import elem_data_single_string, get_fbx_uuid_from_key

    original(root, arm_obj, scene_data)
    skins = scene_data.data_deformers_skin.get(arm_obj)
    if not skins:
        return
    # An element holds its values packed: the id as the 8 bytes it is written in.
    written = {e.props[0]: e for e in root.elems if e.id == b"Deformer" and e.props}
    for skin_key, mesh, _clusters in skins.values():
        skin = written.get(get_fbx_uuid_from_key(skin_key).to_bytes(8, "little", signed=True))
        if skin is None or any(child.id == b"SkinningType" for child in skin.elems):
            continue
        volume = any(
            m.type == "ARMATURE" and m.object == arm_obj.bdata and m.use_deform_preserve_volume
            for m in mesh.bdata.modifiers
        )
        elem_data_single_string(skin, b"SkinningType", b"DualQuaternion" if volume else b"Linear")


def _written_skins() -> dict:
    """``{mesh: method}`` (``ptk.FbxFile.skinning_methods``) the FBX writer
    states for a mesh its Armature modifier preserves the volume of and one it
    does not, as it stands (the stock writer, or the replacement inside
    :meth:`~pythontk.UpstreamPatch.applied`).

    Written from a scene of its own, removed after. Shared by the probe below
    and by ``test_fbx_utils`` (internal: a fixture, not surface), so both
    measure one file.
    """
    import os
    import tempfile

    import bpy

    scene = bpy.data.scenes.new("written_skins")
    arm = bpy.data.armatures.new("written_skins")
    rig = bpy.data.objects.new("written_skins", arm)
    meshes, objects = [], []
    try:
        scene.collection.objects.link(rig)
        with bpy.context.temp_override(
            scene=scene, view_layer=scene.view_layers[0], object=rig, active_object=rig
        ):
            scene.view_layers[0].objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.edit_bones.new("bend")
            bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")
            for name, volume in (("twisted", True), ("bent", False)):
                mesh = bpy.data.meshes.new(name)
                mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, 1)], [], [(0, 1, 2)])
                obj = bpy.data.objects.new(name, mesh)
                meshes.append(mesh), objects.append(obj)
                scene.collection.objects.link(obj)
                obj.parent = rig
                obj.vertex_groups.new(name="bend").add(range(3), 1.0, "REPLACE")
                skin = obj.modifiers.new("Armature", "ARMATURE")
                skin.object, skin.use_deform_preserve_volume = rig, volume
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "skins.fbx")
                bpy.ops.export_scene.fbx(filepath=path, bake_anim=False)
                return ptk.FbxFile.load(path).skinning_methods()
    finally:
        bpy.data.batch_remove([*objects, rig, *meshes, arm])
        bpy.data.scenes.remove(scene)


@SKIN_METHODS.detects
def _methods_still_unstated() -> bool:
    """Whether the STOCK writer still states no method for either skin."""
    return not _written_skins()


ORTHO_WRITTEN = ptk.UpstreamPatch(
    name="io_scene_fbx: an orthographic camera is written with its scale for its zoom",
    target="io_scene_fbx.export_fbx_bin:fbx_data_camera_elements",
    reason=(
        "It writes ortho_scale, a width in scene units, as OrthoZoom, which the FBX "
        "SDK counts in views 30 of the file's units wide (Maya writes a 150 cm wide "
        "camera as 5): a camera 1.5 m wide landed in Maya 45 cm wide (measured on "
        "5.1.2)."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@ORTHO_WRITTEN.replaces
def _write_camera(original, root, cam_obj, scene_data) -> None:
    """Write the camera as upstream does, its ``OrthoZoom`` restated as the
    format counts it: the view's WIDTH, whichever side ``ortho_scale`` measures
    here (the longer one, or the one the camera's Sensor Fit names)."""
    from io_scene_fbx.fbx_utils import elem_props_set

    original(root, cam_obj, scene_data)
    camera = cam_obj.bdata.data
    wide = camera.ortho_scale
    if camera.type == "ORTHO":
        corners = [corner.x for corner in camera.view_frame(scene=scene_data.scene)]
        wide = max(corners) - min(corners)
    for props in (e for e in root.elems[-1].elems if e.id == b"Properties70"):
        props.elems[:] = [p for p in props.elems if p.props[0][4:] != b"OrthoZoom"]  # after its length
        elem_props_set(
            props, "p_double", b"OrthoZoom", wide * scene_data.settings.global_scale / ptk.FbxWriter.ZOOM_WIDTH
        )


def _written_zoom(width: int = 1920, height: int = 1080) -> float:
    """The ``OrthoZoom`` the FBX writer states, as it stands (the stock writer,
    or the replacement inside :meth:`~pythontk.UpstreamPatch.applied`), for an
    orthographic camera whose ``ortho_scale`` is 1.5 in a scene of meters
    rendered *width* by *height*: 5, a view 150 cm wide, for a wide picture.

    Written from a scene of its own, removed after. Shared by the probe below
    and by ``test_fbx_utils`` (internal: a fixture, not surface), so both
    measure one file.
    """
    import os
    import tempfile

    import bpy

    scene = bpy.data.scenes.new("written_zoom")
    camera = bpy.data.cameras.new("written_zoom")
    obj = bpy.data.objects.new("written_zoom", camera)
    try:
        scene.collection.objects.link(obj)
        scene.render.resolution_x, scene.render.resolution_y = width, height
        camera.type, camera.ortho_scale = "ORTHO", 1.5
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "zoom.fbx")
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                bpy.ops.export_scene.fbx(filepath=path, bake_anim=False)
            fbx = ptk.FbxFile.load(path, raw_payloads=False)
        return next(
            row["props"][4]
            for record in fbx.iter_objects()
            if record["name"] == "NodeAttribute"
            for block in record["children"]
            if block["name"] == "Properties70"
            for row in block["children"]
            if row["props"][0] == b"OrthoZoom"
        )
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.cameras.remove(camera)
        bpy.data.scenes.remove(scene)


@ORTHO_WRITTEN.detects
def _scale_still_written_as_zoom() -> bool:
    """Whether the STOCK writer still states that camera's zoom as its scale."""
    return abs(_written_zoom() - 5.0) > 1e-4


PUNCTUAL_SPEC = ptk.UpstreamPatch(
    name="io_scene_gltf2: a light is written against KHR_lights_punctual",
    target="io_scene_gltf2.blender.exp.lights:gather_lights_punctual",
    reason=(
        "KHR_lights_punctual holds a spot's innerConeAngle below its "
        "outerConeAngle and a color within 0 to 1. light_spots' "
        "__gather_inner_cone_angle writes spot_size / 2 * (1 - spot_blend), the "
        "outer angle itself for a spot with no soft edge, and lights' "
        "__gather_color multiplies the color by temperature_color, a blackbody "
        "color kept at its luminance, past 1 for a warm light. Nothing is "
        "replaced: pythontk restates each light the writer wrote "
        "(ptk.MeshConvert.state_written_glb_lights, which "
        "LightmapWebExport._state_lights runs: the cone's limits are "
        "LightStatement.punctual's, the color the statement's). Delete this entry, "
        "and the _lights module's account of the two, when the writer keeps both "
        "within the spec."
    ),
    tracker="https://github.com/KhronosGroup/glTF-Blender-IO/issues",
)


def _written_spot(restated: bool = False) -> dict:
    """The ``KHR_lights_punctual`` light the glTF writer states for one spot
    with no soft edge (``spot_blend`` 0) and a warm color temperature (2000 K),
    from a scene of its own, removed after; with *restated*, as the file holds
    it once ``ptk.MeshConvert.state_written_glb_lights`` has stated it.

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture,
    not surface), so the defect and its correction are measured on one file.
    """
    import os
    import tempfile

    import bpy

    scene = bpy.data.scenes.new("written_spot")
    light = bpy.data.lights.new("written_spot", "SPOT")
    spot = bpy.data.objects.new("written_spot", light)
    try:
        scene.collection.objects.link(spot)
        light.spot_size, light.spot_blend = 1.0, 0.0
        light.use_temperature, light.temperature = True, 2000.0
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "spot.glb")
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                bpy.ops.export_scene.gltf(
                    filepath=path, export_format="GLB", export_lights=True, use_active_scene=True
                )
            if restated:
                from blendertk.light_utils.light_statements import LightStatements

                ptk.MeshConvert.state_written_glb_lights(path, LightStatements._file_entries([spot])[0])
            with ptk.MeshConvert.open_glb(path) as edit:
                return dict(edit.gltf["extensions"]["KHR_lights_punctual"]["lights"][0])
    finally:
        bpy.data.objects.remove(spot)
        bpy.data.lights.remove(light)
        bpy.data.scenes.remove(scene)


@PUNCTUAL_SPEC.detects
def _spot_still_off_spec() -> bool:
    """Whether the STOCK glTF writer still states that spot's inner angle at its
    outer one, or a color component past 1."""
    written = _written_spot()
    cone = written.get("spot") or {}
    return cone.get("innerConeAngle", 0.0) >= cone.get("outerConeAngle", 0.0) or max(
        written.get("color", (1.0, 1.0, 1.0))
    ) > 1.0
