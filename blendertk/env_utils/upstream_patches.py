# !/usr/bin/python
# coding=utf-8
"""Defects in Blender's own Python that blendertk corrects, each with the probe
that retires it.

ONE home, so "what do we patch, and does it still need patching?" is a file to
read rather than a search for ``setattr``. Every entry is a
:class:`pythontk.UpstreamPatch`: the target, the finding that justifies it, the
replacement, and a probe that reproduces the defect against the STOCK code.
``test_fbx_utils`` sweeps them and asserts each is still needed, so the release
that fixes one upstream makes that test fail and name the patch to delete.

Nothing here is applied at import. A patch is a ``with`` block at the one call
site that needs it (:meth:`blendertk.FbxUtils.import_fbx`), so a caller that
never asked for the correction never gets it, and a traceback through the
patched frame comes from a module whose source is right here.
"""

from types import SimpleNamespace

import pythontk as ptk

__all__ = [
    "KEY_INTERPOLATION",
    "LIGHT_SHADOWS",
    "NODE_OFFSETS",
    "NODE_SETTINGS",
    "PROPERTY_REPRS",
    "PUNCTUAL_SPEC",
    "SIBLING_ARMATURES",
    "TURNED_PARENTS",
    "USD_COVERAGE",
]


SIBLING_ARMATURES = ptk.UpstreamPatch(
    name="io_scene_fbx: sibling armatures skipped on import",
    target="io_scene_fbx.import_fbx:FbxImportHelperNode.collect_armature_meshes",
    reason=(
        "Its non-armature branch walks self.children LIVE while each armature it "
        "recurses into re-parents its skinned meshes out of that same list "
        "(mesh.parent = armature -> children.remove(mesh)). Every removal ahead of "
        "the cursor slides the next sibling into the slot just visited, so sibling "
        "armatures alternate bind/skip. find_armatures, in the same class, already "
        "snapshots with tuple(self.children); this method does not. Measured on a "
        "Maya payload, whose flatten leaves one armature per skin at the scene ROOT "
        "in name order: of 7 skinned meshes only 4 arrived with an ARMATURE "
        "modifier, the other 3 keeping their vertex groups and sitting in the bind "
        "pose while their skeleton animated. Blender's own round trip never hits it "
        "-- Blender parents a skinned mesh UNDER its armature, so no root list is "
        "mutated."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@SIBLING_ARMATURES.replaces
def _collect_armature_meshes(original, self) -> None:
    """Visit a snapshot of the children, so a re-parent cannot skip a sibling.

    Only the non-armature branch is ours; the armature branch is delegated to
    Blender, so the matrix work stays upstream's and only the iteration changed.
    """
    if self.is_armature:
        return original(self)
    for child in tuple(self.children):
        child.collect_armature_meshes()


def _armature_tree(count: int = 7):
    """``(root, armatures)``: a root holding *count* meshes and then *count*
    single-bone armatures, one skin each.

    The shape a Maya payload produces, where the flatten leaves every skeleton
    group at the scene ROOT in name order, after the mesh it deforms. Shared by
    the probe below and by ``test_fbx_utils`` (internal: a fixture, not surface), which runs it under
    :meth:`~pythontk.UpstreamPatch.applied` to check the replacement binds all of
    them -- one fixture, so "the bug is still there" and "our fix still works"
    can never be measured against different trees.
    """
    from io_scene_fbx.import_fbx import FbxImportHelperNode as helper
    from mathutils import Matrix

    def node(name, is_bone=False, is_armature=False):
        made = helper(None, None, None, is_bone)
        made.fbx_name = name
        made.matrix = Matrix()
        made.is_armature = is_armature
        return made

    root = node("root")
    meshes = [node(f"mesh{i}") for i in range(count)]
    armatures = [node(f"arm{i}", is_armature=True) for i in range(count)]
    for child in meshes + armatures:
        child.parent = root
    for index, armature in enumerate(armatures):
        bone = node(f"bone{index}", is_bone=True)
        bone.parent = armature
        bone.armature = armature
        bone.clusters.append((None, {meshes[index]}))
        meshes[index].armature_setup[armature] = (Matrix(), Matrix())

    return root, armatures


@SIBLING_ARMATURES.detects
def _sibling_armatures_still_skipped() -> bool:
    """Whether the STOCK importer still skips half the sibling armatures.

    Stock, they alternate bind/skip; reversing the child order alone binds all of
    them, which is what identifies this as an iteration-order defect rather than
    a skinning one.
    """
    root, armatures = _armature_tree()
    root.collect_armature_meshes()
    return sum(1 for armature in armatures if armature.meshes) != len(armatures)


NODE_OFFSETS = ptk.UpstreamPatch(
    name="io_scene_fbx: a node's own offset moves what hangs under it",
    target="io_scene_fbx.import_fbx:FbxImportHelperNode.make_bind_pose_local",
    reason=(
        "FBX's geometric transform moves what a node draws and is not inherited, as "
        "blen_read_object_transform_do's own comment says. The importer puts it in "
        "the object's matrix and hands its children none of the inverse, so each "
        "stands off by it. Maya writes one for a locator whose transforms were "
        "frozen: a production scene's parts, each in a locator of its own, arrived "
        "at about twice their place, 10 m off (156 objects of one scene)."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@NODE_OFFSETS.replaces
def _make_bind_pose_local(original, self, parent_matrix=None) -> None:
    """Take each node's own offset out of what hangs under it, then make the bind
    poses local to where each parent stands without it.

    The empty itself stays where the file draws it, a locator at its cross. A node
    that becomes an armature draws nothing of its own, and its bones are read off
    the file's bind pose: its offset is dropped instead.
    """
    from mathutils import Matrix

    if parent_matrix is None:
        parent_matrix = Matrix()
        skinned = set()  # each goes to its armature, its place worked out from there
        self.collect_skeleton_meshes(skinned)
        _keep_offsets(self, skinned)
    if self.bind_matrix:
        own = below = parent_matrix.inverted_safe() @ self.bind_matrix
    else:
        own = self.matrix.copy() if self.matrix else None
        below = self.matrix_as_parent
    self.bind_matrix = own
    if below:
        parent_matrix = parent_matrix @ below
    for child in self.children:
        child.make_bind_pose_local(parent_matrix)


def _keep_offsets(node, skinned) -> None:
    """Undo *node*'s own offset for its children, and theirs for what is below."""
    offset = node.matrix_geom
    if offset and not offset.is_identity and not node.is_bone:
        if node.is_armature:
            node.matrix, node.matrix_geom = node.matrix_as_parent.copy(), None
            node.fbx_transform_data = node.fbx_transform_data._replace(
                geom_loc=[0.0] * 3, geom_rot=[0.0] * 3, geom_sca=[1.0] * 3
            )
        else:
            # ``find_correction_matrix`` keeps it, and puts its own before it.
            for child in node.children:
                if child not in skinned:
                    child.pre_matrix = offset.inverted_safe()
    for child in node.children:
        _keep_offsets(child, skinned)


def _offset_tree():
    """``(placed, want)``: two locators frozen in place, one in the other, the
    inner holding a part and a joint that a mesh beside it is skinned to; *placed*
    runs the importer's own steps on them and answers ``{name: where Blender has
    it}``, *want* is where the file says.

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture, not
    surface), so both measure one tree.
    """
    import io_scene_fbx.import_fbx as importer
    from mathutils import Matrix

    def node(name, parent, at=(0, 0, 0), drawn=(0, 0, 0), is_bone=False):
        zero, one = [0.0] * 3, [1.0] * 3
        made = importer.FbxImportHelperNode(
            None,
            None,
            importer.FBXTransformData(
                list(map(float, at)), list(map(float, drawn)),
                zero, zero, zero, zero, zero, "XYZ", Matrix(), zero,
                one, zero, zero, one,
            ),
            is_bone,
        )
        made.fbx_name, made.parent = name, parent
        return made

    def placed():
        root = node("root", None)
        root.is_root = True
        outer = node("outer", root, at=(1, 0, 0), drawn=(10, 20, 30))
        inner = node("inner", outer, at=(0, 2, 0), drawn=(5, 0, 0))
        nodes = [node("part", inner, at=(0, 0, 3))]
        rig = node("rig", inner, drawn=(7, 7, 7))
        rig.is_armature = rig.has_bone_children = True
        joint = node("joint", rig, at=(0, 4, 0), is_bone=True)
        joint.bind_matrix = Matrix.Translation((1, 6, 0))
        skin = node("skin", inner, at=(0, 0, 8))
        joint.clusters = [(None, {skin})]
        root.make_bind_pose_local()
        root.collect_armature_meshes()
        root.find_correction_matrix(
            SimpleNamespace(
                global_matrix=Matrix(), bake_space_transform=False, automatic_bone_orientation=False,
                bone_correction_matrix=None,
            )
        )

        def world(item, matrix=None):
            matrix = item.get_matrix() if matrix is None else matrix
            return world(item.parent) @ matrix if item.parent else matrix

        found = {item.fbx_name: world(item).translation[:] for item in nodes + [outer, inner, skin, joint]}
        found["joint at rest"] = world(joint, joint.get_bind_matrix()).translation[:]
        return found

    return placed, {
        "outer": (11, 20, 30),
        "inner": (6, 2, 0),
        "part": (1, 2, 3),
        "skin": (1, 2, 8),
        "joint": (1, 6, 0),
        "joint at rest": (1, 6, 0),
    }


@NODE_OFFSETS.detects
def _offsets_still_inherited() -> bool:
    """Whether the STOCK importer still moves a part by its locator's offset."""
    placed, want = _offset_tree()
    return max(abs(a - b) for a, b in zip(placed()["part"], want["part"])) > 1e-3


NODE_SETTINGS = ptk.UpstreamPatch(
    name="io_scene_fbx: a node's settings flagged as a person's are not read",
    target="io_scene_fbx.import_fbx:blen_read_object_transform_preprocess",
    reason=(
        "elem_props_find_first passes over every property flagged as a person's. "
        "Maya gives nodes the format's own settings as attributes when it imports a "
        "mesh several of them share, and writes such a node's rotation order, "
        "pre-rotation and pivots once, under that flag: the part is turned in the "
        "wrong order (a production part 1.4 cm off). The FBX SDK reads them by name."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@NODE_SETTINGS.replaces
def _read_transform_settings(original, fbx_props, *args, **kwargs):
    """Hand Blender's reader the settings as the format spells them, where the node
    states them under the flag alone."""
    stated = fbx_props[0] if type(fbx_props) is tuple else fbx_props
    if stated is not None:
        own = {prop.props[0] for prop in stated.elems if b"U" not in prop.props[3]}
        flagged = [
            prop
            for prop in stated.elems
            if b"U" in prop.props[3]
            and prop.props[0] not in own
            and prop.props[0].decode("utf-8", "replace") in ptk.FbxFile.NODE_PROPERTIES
        ]
        if flagged:
            native = [
                prop._replace(props=[prop.props[0], prop.props[1].replace(b"Enum", b"enum"), b"", b"", *prop.props[4:]])
                for prop in flagged
            ]
            stated = stated._replace(elems=[*stated.elems, *native])
            fbx_props = (stated, *fbx_props[1:]) if type(fbx_props) is tuple else stated
    return original(fbx_props, *args, **kwargs)


def _turned_part(native: bool = False):
    """The transform the importer reads off a node whose rotation order (ZXY) and
    pre-rotation are flagged as a person's, as Maya writes one; with *native* it
    states another order of its own too (XZY), as Blender's exporter writes one.

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture, not
    surface), so both measure one node.
    """
    import io_scene_fbx.import_fbx as importer
    from io_scene_fbx.parse_fbx import FBXElem
    from mathutils import Matrix

    def prop(name, kind, flag, *values):
        types = bytearray(b"SSSS" + b"".join(b"D" if isinstance(v, float) else b"I" for v in values))
        return FBXElem(b"P", [name, kind, b"", flag, *values], types, [])

    stated = [
        prop(b"RotationOrder", b"Enum", b"A+U", 4),
        prop(b"RotationActive", b"Bool", b"A+U", 1),
        prop(b"PreRotation", b"Vector", b"A+U", 0.0, 90.0, 0.0),
    ]
    if native:
        stated.append(prop(b"RotationOrder", b"enum", b"", 1))
    template = FBXElem(b"Properties70", [], bytearray(), [prop(b"RotationOrder", b"enum", b"", 0)])
    return importer.blen_read_object_transform_preprocess(
        (FBXElem(b"Properties70", [], bytearray(), stated), template), None, Matrix(), True
    )


@NODE_SETTINGS.detects
def _flagged_settings_still_unread() -> bool:
    """Whether the STOCK importer still turns such a node in the default order."""
    return _turned_part().rot_ord != "ZXY"


KEY_INTERPOLATION = ptk.UpstreamPatch(
    name="io_scene_fbx: every key reads as linear on import",
    target="io_scene_fbx.import_fbx:blen_read_animations_action_item",
    reason=(
        "A key's interpolation and tangents (KeyAttrFlags, KeyAttrDataFloat) are "
        "never read: 'correctly interpolating the keyframe values is a TODO', says "
        "_combine_curve_keyframe_times. A move that eases plays at a constant speed "
        "(2.8 of 40 cm off half way, from Maya), a step is a ramp to its next key, "
        "and a rotation goes through a matrix, so a wheel keyed 0 to 360 stands "
        "still. A file baked to a key per frame shows none of it, which is how "
        "Blender's own exporter writes one."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@KEY_INTERPOLATION.replaces
def _read_interpolated(
    original, channelbag, item, cnodes, fps, anim_offset, global_scale, shape_key_deforms, fbx_ktime
):
    """Hand Blender the curves as keys a straight line plays, then put the
    authored keys back.

    The importer stays upstream's: its axis conversion, its matrices, its units.
    It reads a key on every frame a curve eases, steps or turns over
    (``ptk.FbxFile.sampled_keys``); the fcurves it made are then written with the
    file's own key times and the tangents or steps that play those samples
    (``ptk.MathUtils.fit_spans``). An item whose curves are straight, or keyed on
    every frame, is read by upstream alone.
    """
    import numpy as np

    read, stated, spans = {}, {}, []
    for uuid, (curves, fbxprop) in cnodes.items():
        prop = fbxprop.decode("utf-8", "replace")
        taken = {}
        for curve_id, ((element, blen_data), channel) in curves.items():
            arrays = {
                child.id.decode("ascii", "replace"): child.props[0]
                for child in element.elems
                if child.props and child.id.startswith(b"Key")
            }
            times = np.asarray(arrays.get("KeyTime", ()), dtype=np.int64)
            sampled = None
            if len(times) > 1 and (np.diff(times) > 0).all():
                sampled = ptk.FbxFile.sampled_keys(
                    arrays, prop, fps, fbx_ktime, straight=fbxprop != b"Lcl Rotation"
                )
            stated.setdefault(fbxprop.startswith(b"Lcl "), []).append(times)
            if sampled is not None:
                element = _with_keys(element, *sampled)
                times = np.asarray(sampled[0], dtype=np.int64)
            spans.append((fbxprop.startswith(b"Lcl "), times, sampled is not None))
            taken[curve_id] = ((element, blen_data), channel)
        read[uuid] = (taken, fbxprop)
    if not any(changed for _transform, _times, changed in spans):
        return original(
            channelbag, item, cnodes, fps, anim_offset, global_scale, shape_key_deforms, fbx_ktime
        )

    made = []

    def new(*args, **kwargs):
        made.append(channelbag.fcurves.new(*args, **kwargs))
        return made[-1]

    original(
        SimpleNamespace(fcurves=SimpleNamespace(new=new)),
        item, read, fps, anim_offset, global_scale, shape_key_deforms, fbx_ktime,
    )
    # What an fcurve's keys were read at: an object's and a bone's nine or ten
    # share every time its transform curves have, any other property its own.
    transforms = [times for transform, times, _changed in spans if transform]
    axes = [(np.unique(np.concatenate(transforms)), stated[True])] if transforms else []
    axes += [(times, stated[False]) for transform, times, changed in spans if changed and not transform]
    for fcurve in made:
        for ticks, keyed in axes:
            frames = ticks * (fps / fbx_ktime) + anim_offset
            if _written_at(fcurve, frames):
                _refit(fcurve, ticks, frames, np.unique(np.concatenate(keyed)), fbx_ktime / fps)
                break


def _with_keys(element, times, values):
    """A copy of an ``AnimationCurve`` *element* that states these keys."""
    from array import array

    held = {b"KeyTime": array("q", times), b"KeyValueFloat": array("d", values)}
    return element._replace(
        elems=[
            child._replace(props=[held[child.id]]) if child.id in held else child for child in element.elems
        ]
    )


def _written_at(fcurve, frames) -> bool:
    """Whether *fcurve*'s keys are the ones *frames* lists."""
    import numpy as np

    from blendertk.anim_utils._anim_utils import AnimUtils

    if len(fcurve.keyframe_points) != len(frames):
        return False
    return np.allclose(AnimUtils.key_times(fcurve), frames, rtol=1e-6, atol=1e-2)


def _refit(fcurve, ticks, frames, keyed, frame_ticks) -> None:
    """Write *fcurve*, straight from sample to sample, as the keys it was
    sampled from.

    Parameters:
        ticks, frames: When each of its samples is, in the file's ticks and in
            frames.
        keyed: The ticks the file has keys at.
        frame_ticks: One frame, in ticks.
    """
    import numpy as np

    from blendertk.anim_utils._anim_utils import AnimUtils, _AnimUtilsInternal

    values = np.asarray(AnimUtils.key_arrays(fcurve)[1])
    # Within what a 32-bit matrix keeps of the value, and a hair of the move.
    bound = 1e-4 * np.ptp(values) + 2e-6 * max(1.0, np.abs(values).max())
    is_key = np.isin(ticks, keyed)
    # A step: two samples closer than any two frames, one of them added for it.
    edges = np.flatnonzero(np.diff(ticks) < frame_ticks * 0.1)
    jumps = [i for i in edges if abs(values[i + 1] - values[i]) > bound]
    # The samples to fit: an edge this curve does not step at is none of its keys.
    used = np.ones(len(ticks), dtype=bool)
    for i in edges:
        if i not in jumps:
            used[i if is_key[i + 1] else i + 1] = False
    runs, start = [], 0
    for end in [*(i + 1 for i in jumps), len(ticks)]:
        runs.append([i for i in range(start, end) if used[i]])
        start = end
    keys = []
    for number, run in enumerate(runs):
        steps = number < len(runs) - 1
        at = np.asarray(run)
        keep, into, out = ptk.MathUtils.fit_spans(
            frames[at], values[at], np.flatnonzero(is_key[at]), bound
        )
        fitted = []
        for k, sample in enumerate(keep):
            mode = "LINEAR"
            if k + 1 < len(keep):
                later = keep[k + 1]
                chord = (values[at[later]] - values[at[sample]]) / (frames[at[later]] - frames[at[sample]])
                if out[k] != chord or into[k + 1] != chord:
                    mode = "BEZIER"
            fitted.append([float(frames[at[sample]]), float(values[at[sample]]), into[k], out[k], mode])
        if steps:
            # It holds to the next run: from its last key, or, where the hold is
            # that key's whole span, from the one before.
            if len(fitted) > 1 and not is_key[at[keep[-1]]] and abs(fitted[-1][1] - fitted[-2][1]) <= bound:
                if fitted[-2][4] == "LINEAR":
                    fitted.pop()
            fitted[-1][4] = "CONSTANT"
        keys += fitted
    if len(keys) > 1:
        _AnimUtilsInternal._write_fitted_keys(fcurve, keys)


def _eased_camera():
    """``(camera, read)``: a camera whose focal length eases 0 to 8 over
    four frames, then steps to 2, as the importer is handed it, and what reads it
    into an fcurve.

    Shared by the probe below and by ``test_fbx_utils`` (internal: a fixture, not
    surface), so both measure one curve. The caller removes the camera.
    """
    from array import array

    import bpy
    import io_scene_fbx.import_fbx as importer
    from io_scene_fbx.parse_fbx import FBXElem

    ktime = ptk.FbxFile.TICKS_PER_SECOND
    cubic, constant = 0x00000008 | 0x00000400, 0x00000002
    fields = {
        b"KeyTime": array("q", [round(f * ktime / 30) for f in (0, 4, 10)]),
        b"KeyValueFloat": array("f", [0.0, 8.0, 2.0]),
        b"KeyAttrFlags": array("i", [cubic, constant, constant]),
        b"KeyAttrDataFloat": array("f", [0.0] * 12),
        b"KeyAttrRefCount": array("i", [1, 1, 1]),
    }
    element = FBXElem(
        b"AnimationCurve", [], bytearray(), [FBXElem(k, [v], bytearray(), []) for k, v in fields.items()]
    )
    camera = bpy.data.cameras.new("eased")

    def read():
        action = bpy.data.actions.new("eased")
        try:
            slot = action.slots.new(camera.id_type, "Slot")
            bag = importer.anim_utils.action_ensure_channelbag_for_slot(action, slot)
            importer.blen_read_animations_action_item(
                bag, camera, {1: ({2: ((element, None), 0)}, b"FocalLength")}, 30, 0.0, 1.0, {}, ktime
            )
            lens = next(fc for fc in bag.fcurves if fc.data_path == "lens")
            return (
                [round(lens.evaluate(f), 4) for f in (0, 1, 2, 4, 7, 10)],
                [(k.co[0], k.interpolation) for k in lens.keyframe_points],
            )
        finally:
            bpy.data.actions.remove(action)

    return camera, read


@KEY_INTERPOLATION.detects
def _keys_still_read_as_linear() -> bool:
    """Whether the STOCK importer still plays an eased move at a constant speed:
    a quarter of the way it stands at 2 of 8, where the file says 1.25."""
    import bpy

    camera, read = _eased_camera()
    try:
        return abs(read()[0][1] - 1.25) > 1e-3
    finally:
        bpy.data.cameras.remove(camera)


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


LIGHT_SHADOWS = ptk.UpstreamPatch(
    name="io_scene_fbx: a file holding a light imports nothing, its shadow read from no property",
    target="io_scene_fbx.import_fbx:blen_read_light",
    reason=(
        "blen_read_light ends by copying the light's shadow setting to Cycles' "
        "(lamp.cycles.cast_shadow = lamp.use_shadow). Cycles keeps it on the light "
        "itself now, use_shadow, which its panel shows as Cast Shadow, and its "
        "CyclesLightSettings has no cast_shadow: the AttributeError aborts the whole "
        "import, so a file stating one light, as every delivered FBX states its "
        "lights, left nothing in the scene (measured on 5.1.2). And it reads the "
        "setting from CastShadow, a property no writer states: the FBX SDK's, "
        "Blender's own writer's and pythontk's is CastShadows, so a light with its "
        "shadow off came in casting one."
    ),
    tracker="https://projects.blender.org/blender/blender/issues (io_scene_fbx)",
)


@LIGHT_SHADOWS.replaces
def _read_light(original, fbx_tmpl, fbx_obj, settings):
    """Read the light as upstream does, its shadow setting read from the
    property the FBX states it in (``CastShadows``) and landing where Cycles
    keeps it: the light's own ``use_shadow``.

    For the call alone, Cycles' light settings answer ``cast_shadow`` with
    their light's ``use_shadow``, so every line of the reader stays upstream's.
    Without Cycles, or with one that states the setting, it is read as it is.
    """
    import bpy
    from io_scene_fbx import import_fbx as reader

    # The type Cycles registered its ``Light.cycles`` pointer with.
    held = getattr(vars(bpy.types.Light).get("cycles"), "keywords", {}).get("type")
    if held is None or "cast_shadow" in held.bl_rna.properties:
        lamp = original(fbx_tmpl, fbx_obj, settings)
    else:
        held.cast_shadow = property(
            lambda self: self.id_data.use_shadow,
            lambda self, value: setattr(self.id_data, "use_shadow", value),
        )
        try:
            lamp = original(fbx_tmpl, fbx_obj, settings)
        finally:
            del held.cast_shadow
    props = (
        reader.elem_find_first(fbx_obj, b"Properties70"),
        reader.elem_find_first(fbx_tmpl, b"Properties70", reader.fbx_elem_nil),
    )
    lamp.use_shadow = reader.elem_props_get_bool(props, b"CastShadows", lamp.use_shadow)
    return lamp


def _read_spot():
    """``(stated, read)``: a spot set apart from every default, as set and as
    the FBX reader reads it back from what the FBX writer wrote of it, each as
    it stands (stock, or the replacement inside
    :meth:`~pythontk.UpstreamPatch.applied`); *read* is None where the reader
    aborted on it.

    Written and read in a scene of its own, removed after. Shared by the probe
    below and by ``test_fbx_utils`` (internal: a fixture, not surface), so both
    measure one file.
    """
    import math
    import os
    import tempfile

    import bpy

    stated = {
        "energy": 250.0,
        "color": (1.0, 0.5, 0.25),
        "spot_size": math.radians(60.0),
        "spot_blend": 0.25,
        "use_shadow": False,
    }
    scene = bpy.data.scenes.new("read_spot")
    light = bpy.data.lights.new("read_spot", "SPOT")
    spot = bpy.data.objects.new("read_spot", light)
    kept = set(bpy.data.objects) | set(bpy.data.lights)
    try:
        scene.collection.objects.link(spot)
        for setting, value in stated.items():
            setattr(light, setting, value)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "spot.fbx")
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                bpy.ops.export_scene.fbx(filepath=path, bake_anim=False)
                try:
                    bpy.ops.import_scene.fbx(filepath=path)
                except RuntimeError as error:
                    if "cast_shadow" not in str(error):
                        raise
                    return stated, None
        read = next(o.data for o in scene.objects if o not in kept and o.type == "LIGHT")
        return stated, {
            setting: tuple(read.color) if setting == "color" else getattr(read, setting)
            for setting in stated
        }
    finally:
        made = [d for held in (bpy.data.objects, bpy.data.lights) for d in held if d not in kept]
        bpy.data.batch_remove([*made, spot, light])
        bpy.data.scenes.remove(scene)


@LIGHT_SHADOWS.detects
def _lights_still_abort() -> bool:
    """Whether the STOCK reader still aborts on a light the STOCK writer wrote,
    or reads it with another shadow setting than the one written."""
    stated, read = _read_spot()
    return read is None or read["use_shadow"] != stated["use_shadow"]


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
