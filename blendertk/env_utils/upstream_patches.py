# !/usr/bin/python
# coding=utf-8
"""Defects in Blender's own readers, writers and frame evaluation that blendertk
corrects, each with the probe that retires it.

ONE home, so "what do we patch, and does it still need patching?" is a file to
read rather than a search for ``setattr``. Every entry is a
:class:`pythontk.UpstreamPatch`: the target, the finding that justifies it, the
replacement (a **stand-in**, for a compiled reader, names the code of ours that
fills the gap instead), and a probe that reproduces the defect against the STOCK
code. ``test_fbx_utils`` sweeps them and asserts no patch has a verdict, so the release
that fixes one upstream makes that test fail and name the patch to delete.

Nothing here is applied at import. A patch is a ``with`` block at the one call
site that needs it (:meth:`blendertk.FbxUtils.export`), so a caller that
never asked for the correction never gets it, and a traceback through the
patched frame comes from a module whose source is right here.
"""

import contextlib
import logging
from types import SimpleNamespace

import pythontk as ptk

__all__ = [
    "FBX_NODES",
    "FBX_OPACITY",
    "BENT_BEFORE_PLACED",
    "DRIVEN_APART",
    "KEYED_AND_DRIVEN",
    "LINKED_MEDIA",
    "LINKED_NAMES",
    "LINKED_NODES",
    "LINKED_PICTURES",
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

    def __init__(self, fps: float = 30.0, creator: str = "fixture", original_up: int = 1):
        #: The up axis the scene stood on, as its writer says (``OriginalUpAxis``): Y, the
        #: file's own, as Maya writes one of its scenes; -1 as Blender's writer does, which
        #: turns each root of its Z-up scene into the file's axes.
        self.fps, self.creator, self.original_up = fps, creator, original_up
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
                            ("CoordAxis", 0), ("CoordAxisSign", 1), ("OriginalUpAxis", self.original_up),
                            ("OriginalUpAxisSign", 1), ("TimeMode", 14)):  # fmt: skip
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

            CoreUtils.frame_player(scene)(frame)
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


def _blender_version() -> str:
    import bpy

    return ".".join(map(str, bpy.app.version))


#: What dates a patch of Blender itself: the version that runs, and the oldest supported.
BLENDER = {"version": _blender_version, "oldest": "5.1.0"}

KEYED_AND_DRIVEN = ptk.UpstreamPatch(
    name="Scene.frame_set: what has keys and a driver may keep the value of the frame before",
    target="bpy:app.handlers.frame_change_pre",
    reason=(
        "Where a property has a driver, muted or not, the dependency graph reads the value its "
        "evaluated copy holds and writes it back (DRIVER_UNSHARE), and no relation orders that against "
        "the step that plays the property's keys. On several threads the old value may land over the new "
        "one, and what reads the frame reads the frame before: a sampler, and each of Blender's exporters "
        "(5.1.2: up to 1.4 of a hundred reads; 87 of the 450 channels of one FBX had a frame out of "
        "step). It is compiled, so nothing is replaced: CoreUtils.frame_player and "
        "CoreUtils.frames_settled give each such property its curve's value before the frame is "
        "evaluated, in every version: what NLA strips play was not measured in 5.3. 5.3.1 has the fix (none "
        "of 2.3 million reads late), 5.3.0 was not asked. Delete CoreUtils._set_ahead and "
        "_number_at, what _settler does with them, and this entry when no supported Blender needs them."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (dependency graph)",
    fixed_in="5.3.1",
    **BLENDER,
)

DRIVEN_APART = ptk.UpstreamPatch(
    name="Scene.frame_set: a driven bone or custom property may keep the value of the frame before",
    target="bpy:app.handlers.frame_change_pre",
    reason=(
        "Where a data-block has a driver that must wait for the step that writes the held values back "
        "(DRIVER_UNSHARE), muted or not, that step writes back what every driver of it plays. The drivers of "
        "custom properties and of pose bones are known not to need it, so no relation orders them against "
        "it: the old value may land over the new one (5.3.1: a rig of 100 driven bones, its object's place "
        "driven too, had some 23 bones a frame behind in a hundred frames; 7 of a hundred custom properties). "
        "It is compiled, so nothing is replaced: CoreUtils.frame_player and CoreUtils.frames_settled evaluate "
        "the frame again. Delete CoreUtils.SETTLED_CUSTOM and _evaluations, what _settler does with them, and "
        "this entry when a frame reads as itself."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (dependency graph)",
    **BLENDER,
)

BENT_BEFORE_PLACED = ptk.UpstreamPatch(
    name="Scene.frame_set: a mesh is bent by the lattice it hangs under from where it stood a frame before",
    target="bpy:app.handlers.frame_change_post",
    reason=(
        "What hangs under a lattice by the parent type that bends it (Lattice) is bent as a Lattice modifier "
        "would, from its own place; no relation has its geometry wait for that place, where a modifier's has. "
        "One that moves through its lattice is drawn, and sampled, as its place of the frame before gives it "
        "(5.1.2: each of 1,600 frames stepped), and one that is still in it now and then on a file's first "
        "frame. It is compiled, so nothing is replaced: CoreUtils.frame_player and CoreUtils.frames_settled "
        "have its geometry worked out again once the frame is. Delete CoreUtils._bent_again and this entry "
        "when a frame reads as itself."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (dependency graph)",
    **BLENDER,
)


def _raced(scene, count: int = 300, last: int = 40, live: bool = False) -> list:
    """*count* empties in *scene*, each at ``_raced_at`` of every frame from 1 to *last* by straight
    keys, with a driver on its Y that is muted, or *live* (and says frame 0's). A fixture, not surface."""
    import bpy

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.rig_utils._rig_utils import RigUtils

    made = []
    for i in range(count):
        obj = bpy.data.objects.new(f"raced{i:03}", None)
        scene.collection.objects.link(obj)
        for frame in (1, last):
            obj.location = _raced_at(i, frame)
            obj.keyframe_insert("location", frame=frame)
        for curve in CoreUtils.animating_fcurves(obj):
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
        driver = RigUtils._driver_add(obj, "location", 1)
        driver.driver.expression, driver.mute = str(_raced_at(i, 0)[1]), not live
        made.append(obj)
    return made


def _raced_at(index: int, frame: float) -> tuple:
    """Where the empty *index* of :func:`_raced` stands at *frame*."""
    return tuple(rate * frame + index * 0.01 for rate in (1.0, 2.0, 3.0))


def _late_reads(objects, frame: float, graph) -> int:
    """How many of the numbers :func:`_raced` keyed on *objects* say another frame than *frame* in *graph*,
    each driven one aside."""
    late = 0
    for index, obj in enumerate(objects):
        live = [curve.array_index for curve in obj.animation_data.drivers if not curve.mute]
        read = obj.evaluated_get(graph).location
        late += sum(abs(a - b) > 1e-3 for axis, (a, b) in enumerate(zip(read, _raced_at(index, frame))) if axis not in live)
    return late


@KEYED_AND_DRIVEN.detects
def _frames_still_late() -> bool:
    """Whether plain ``Scene.frame_set`` still leaves a number of :func:`_raced` at another frame, in up to
    twenty passes over it: each finds some (``test_upstream_patches`` says how surely), so none in as many is a
    Blender that orders the two."""
    import bpy

    scene = bpy.data.scenes.new("raced")
    objects = _raced(scene)
    try:
        for _ in range(20):
            for frame in range(1, 41):
                scene.frame_set(frame)
                if _late_reads(objects, frame, scene.view_layers[0].depsgraph):
                    return True
        return False
    finally:
        actions = [obj.animation_data.action for obj in objects]
        bpy.data.batch_remove([*objects, *actions])
        bpy.data.scenes.remove(scene)


def _driven_apart(scene, count: int = 200) -> list:
    """*count* empties in *scene*, each with a custom property ``own`` that a driver gives the frame, and a
    muted driver on its Y. A fixture, not surface."""
    import bpy

    from blendertk.rig_utils._rig_utils import RigUtils

    made = []
    for i in range(count):
        obj = bpy.data.objects.new(f"apart{i:03}", None)
        scene.collection.objects.link(obj)
        obj["own"] = 0.0
        RigUtils._driver_add(obj, '["own"]').driver.expression = "frame"
        RigUtils._driver_add(obj, "location", 1).mute = True
        made.append(obj)
    return made


@DRIVEN_APART.detects
def _driven_still_late() -> bool:
    """Whether plain ``Scene.frame_set`` still leaves a number of :func:`_driven_apart` at another frame, in up
    to a hundred passes over it (5.1.2: some 20 reads of each pass late, 5.3.1: 500)."""
    import bpy

    scene = bpy.data.scenes.new("apart")
    objects = _driven_apart(scene)
    try:
        for _ in range(100):
            for frame in range(1, 41):
                scene.frame_set(frame)
                graph = scene.view_layers[0].depsgraph
                if any(abs(obj.evaluated_get(graph)["own"] - frame) > 1e-3 for obj in objects):
                    return True
        return False
    finally:
        bpy.data.batch_remove(objects)
        bpy.data.scenes.remove(scene)


def _caged(scene):
    """A mesh in *scene* that is keyed through a bent, keyed lattice, which it hangs under by the parent type
    that bends it. A fixture, not surface."""
    import bpy

    cage = bpy.data.objects.new("cage", bpy.data.lattices.new("cage"))
    for point in (0, 5):
        cage.data.points[point].co_deform.x -= 0.5
    mesh = bpy.data.meshes.new("caged")
    mesh.from_pydata([(x / 4 - 0.5, y / 4 - 0.5, 0) for y in range(5) for x in range(5)], [], [])
    caged = bpy.data.objects.new("caged", mesh)
    caged.parent = cage
    caged.parent_type = "LATTICE"
    for obj, last in ((cage, 0.3), (caged, 0.6)):
        scene.collection.objects.link(obj)
        for frame, along in ((1, 0.0), (40, last)):
            obj.location.y = along  # the lattice bends by where across it a point is, not by its X
            obj.keyframe_insert("location", frame=frame)
    return caged


def _bent_late(caged, layer) -> bool:
    """Whether *caged*, by :func:`_caged`, is drawn elsewhere in the view layer *layer* than once its geometry is
    worked out again."""

    def drawn():
        return [tuple(vert.co) for vert in caged.evaluated_get(layer.depsgraph).data.vertices]

    now = drawn()
    caged.update_tag(refresh={"DATA"})
    layer.update()
    return any(abs(a - b) > 1e-4 for one, other in zip(now, drawn()) for a, b in zip(one, other))


@BENT_BEFORE_PLACED.detects
def _bent_still_late() -> bool:
    """Whether plain ``Scene.frame_set`` still bends the mesh of :func:`_caged` from another frame's place."""
    import bpy

    scene = bpy.data.scenes.new("caged")
    caged = _caged(scene)
    objects = [caged, caged.parent]
    data = [held for obj in objects for held in (obj.data, obj.animation_data.action)]
    try:
        for frame in range(1, 41):
            scene.frame_set(frame)
            if _bent_late(caged, scene.view_layers[0]):
                return True
        return False
    finally:
        bpy.data.batch_remove([*objects, *data])
        bpy.data.scenes.remove(scene)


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


LINKED_MEDIA = ptk.UpstreamPatch(
    name="io_scene_fbx: the texture of a linked file is embedded from this one's folder",
    target="io_scene_fbx.export_fbx_bin:fbx_data_video_elements",
    reason=(
        "It names an image by the library it is in and then opens it by its path "
        "alone, so a relative path of a linked file is read beside the open one: "
        "the FBX holds no image, with a line in the console, or, where that folder "
        "has a file of the name, another image (measured on 5.1.2)."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@LINKED_MEDIA.replaces
def _write_video(original, root, vid, scene_data) -> None:
    """Write the image as upstream does, a linked file's embedded from where that
    file has it."""
    import bpy
    from io_scene_fbx.fbx_utils import elem_data_single_bytes

    settings = scene_data.settings
    media = settings.media_settings
    if not media.embed_textures or vid.library is None or vid.packed_file is not None:
        return original(root, vid, scene_data)
    settings = settings._replace(media_settings=media._replace(embed_textures=False))
    original(root, vid, scene_data._replace(settings=settings))
    path = bpy.path.abspath(vid.filepath, library=vid.library)
    if path in media.embedded_set:  # upstream embeds a file once
        return
    try:
        with open(path, "rb") as file:
            elem_data_single_bytes(root.elems[-1], b"Content", file.read())
    except OSError as error:
        logging.getLogger(__name__).warning("FBX: %s is not in the file (%s).", vid.name, error)
        return
    media.embedded_set.add(path)


@contextlib.contextmanager
def _linked_picture():
    """``(folder, picture)``: a folder to write in and the image, in it, that a linked
    object's material samples, named relative to the file it is linked from. In the block
    a scene of its own holds that object alone; both go after it.

    The image holds a comment, so its bytes are told from the same picture written again.
    """
    import os
    import struct
    import zlib
    import tempfile

    import bpy
    from blendertk.core_utils._core_utils import CoreUtils

    scene, made, library = bpy.data.scenes.new("linked_media"), [], None
    try:
        with tempfile.TemporaryDirectory() as folder:
            picture, source = os.path.join(folder, "linked_media.png"), os.path.join(folder, "source.blend")
            image = bpy.data.images.new("linked_media", 4, 4)
            image.filepath_raw, image.file_format = picture, "PNG"
            image.save()
            with open(picture, "rb") as file:
                data = file.read()
            said = b"tEXtComment\0the file's own"
            chunk = struct.pack(">I", len(said) - 4) + said + struct.pack(">I", zlib.crc32(said))
            with open(picture, "wb") as file:
                file.write(data[:-12] + chunk + data[-12:])  # before the end chunk
            image.filepath = "//linked_media.png"
            material = bpy.data.materials.new("linked_media")
            tree = CoreUtils.node_tree_of(material, create=True)
            nodes, links = tree.nodes, tree.links
            texture = nodes.new("ShaderNodeTexImage")
            texture.image = image
            shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
            links.new(texture.outputs["Color"], shader.inputs["Base Color"])
            mesh = bpy.data.meshes.new("linked_media")
            mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            mesh.uv_layers.new(name="UVMap")
            mesh.materials.append(material)
            obj = bpy.data.objects.new("linked_media", mesh)
            made += [obj, mesh, material, image]
            bpy.data.libraries.write(source, {obj}, path_remap="NONE")
            bpy.data.batch_remove(made)
            made.clear()
            with bpy.data.libraries.load(source, link=True) as (_have, want):
                want.objects = ["linked_media"]
            library = want.objects[0].library
            scene.collection.objects.link(want.objects[0])
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                yield folder, picture
    finally:
        bpy.data.scenes.remove(scene)
        bpy.data.batch_remove(made)
        if library is not None:
            bpy.data.libraries.remove(library)


def _embedded_from_a_library() -> bool:
    """Whether the FBX writer, as it stands (the stock writer, or the replacement
    inside :meth:`~pythontk.UpstreamPatch.applied`), embeds the image of
    :func:`_linked_picture`.

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture, not
    surface), so both measure one file.
    """
    import os

    import bpy

    with _linked_picture() as (folder, _picture):
        path = os.path.join(folder, "linked.fbx")
        bpy.ops.export_scene.fbx(filepath=path, bake_anim=False, path_mode="COPY", embed_textures=True)
        return [e["name"] for e in ptk.FbxMedia.embedded(path) if e["bytes"]] == ["linked_media.png"]


@LINKED_MEDIA.detects
def _linked_media_still_lost() -> bool:
    """Whether the STOCK writer still looks for a linked image beside this file."""
    return not _embedded_from_a_library()


LINKED_NAMES = ptk.UpstreamPatch(
    name="io_scene_fbx: a linked object and its material are written under other names",
    target="io_scene_fbx.fbx_utils:get_bid_name",
    reason=(
        "It names every linked data-block after its library too "
        "(Crate_L_module.blend), and nothing else does: not the scene, not a GLB, "
        "and not the records the file states, so an engine found no node for a "
        "linked object's lightmap, shadow or rig (measured on 5.1.2). One whose name "
        "another of its kind has keeps upstream's, which tells the two apart."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@LINKED_NAMES.replaces
def _name_linked(original, bid) -> str:
    """The name the scene's records give *bid*."""
    from blendertk.node_utils.data_nodes import DataNodes

    return original(bid) if getattr(bid, "library", None) is None else DataNodes.written_name(bid)


@LINKED_NAMES.detects
def _linked_names_still_made() -> bool:
    """Whether the STOCK writer still adds the library to a linked block's name."""
    from io_scene_fbx.fbx_utils import get_bid_name

    linked = SimpleNamespace(name="Crate", library=SimpleNamespace(name="module.blend"))
    return get_bid_name(linked) != "Crate"


LINKED_NODES = ptk.UpstreamPatch(
    name="io_scene_gltf2: a linked object and another of its name are one name in the file",
    target="io_scene_gltf2.blender.exp.nodes:__gather_name",
    reason=(
        "It names a node after its object alone, and a linked one may share that name "
        "with one of the open file: a reader then lit both with the lightmap of either. "
        "The FBX writer tells them apart (LINKED_NAMES); measured on 5.1.2."
    ),
    tracker="https://github.com/KhronosGroup/glTF-Blender-IO/issues",
)


@LINKED_NODES.replaces
def _name_linked_node(original, blender_object, export_settings) -> str:
    """The name the scene's records give *blender_object*."""
    from blendertk.node_utils.data_nodes import DataNodes

    linked = getattr(blender_object, "library", None) is not None
    name = DataNodes.written_name(blender_object) if linked else None
    return name if linked and name != blender_object.name else original(blender_object, export_settings)


@LINKED_NODES.detects
def _linked_nodes_still_alike() -> bool:
    """Whether the STOCK writer still gives a linked object the name another has."""
    from io_scene_gltf2.blender.exp import nodes

    name_of, settings = getattr(nodes, "__gather_name"), {"gltf_user_extensions": []}
    twins = [SimpleNamespace(name="Crate", library=lib) for lib in (None, SimpleNamespace(name="module.blend"))]
    return len({name_of(twin, settings) for twin in twins}) == 1


LINKED_PICTURES = ptk.UpstreamPatch(
    name="io_scene_gltf2: the image of a linked file is read from this one's folder",
    target="io_scene_gltf2.blender.exp.material.encode_image:ExportImage.encode",
    reason=(
        "It opens an image by its path alone, so a relative path of a linked file is "
        "read beside the open one: where that folder has a file of the name, the GLB "
        "holds another image, and where it has none the image is encoded again "
        "(measured on 5.1.2 and 5.3.1)."
    ),
    tracker="https://github.com/KhronosGroup/glTF-Blender-IO/issues",
)


class _WhereItIs:
    """An image of a linked file whose path is a full one, else that image."""

    def __init__(self, image):
        import bpy

        self._image = image
        self.filepath_raw = bpy.path.abspath(image.filepath_raw, library=image.library)

    def __getattr__(self, name):
        return getattr(self._image, name)


@LINKED_PICTURES.replaces
def _encode_picture(original, self, mime_type, export_settings):
    """Encode as upstream does, each image of a linked file read from where that file
    has it."""
    fills = [fill for fill in self.fills.values() if getattr(getattr(fill, "image", None), "library", None)]
    placed = {fill.image.as_pointer(): _WhereItIs(fill.image) for fill in fills}
    kept = [(fill, fill.image) for fill in fills]
    try:
        for fill, image in kept:
            fill.image = placed[image.as_pointer()]
        return original(self, mime_type, export_settings)
    finally:
        for fill, image in kept:
            fill.image = image


def _carried_from_a_library() -> bool:
    """Whether the glTF writer, as it stands, carries the image of :func:`_linked_picture`
    as that file is. Shared by the probe below and by ``test_fbx_utils``, as
    :func:`_embedded_from_a_library` is."""
    import os

    import bpy

    with _linked_picture() as (folder, picture):
        path = os.path.join(folder, "linked.glb")
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_active_scene=True)
        with open(path, "rb") as glb, open(picture, "rb") as image:
            return image.read() in glb.read()


@LINKED_PICTURES.detects
def _linked_pictures_still_lost() -> bool:
    """Whether the STOCK writer still looks for a linked image beside this file."""
    return not _carried_from_a_library()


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
