# !/usr/bin/python
# coding=utf-8
"""The standing list: scene tools tried over awkward scenes (``blendertk.Trial``) by ``test_trial.py``.

A tool gets a line when it is built or mended: its call, the options worth pairing with the scenes, and
what it must keep. ``known`` states a fault that stays, with its reason; it goes when the fault does.
What lays a mirrored half on the box, deletes faces or decimates is not asked for ``uvs``: two faces
stand in one place then, or none does. Bevel and Bridge have no line: each works on picked edges, and
refuses an object alone.
"""

import bpy

import blendertk as btk
import pythontk as ptk

X, C, E = btk.XformUtils, btk.Components, btk.EditUtils

#: A panel shows the sentence this refusal says; the tool would otherwise turn the instances too.
SHARED = [
    ("raised", {"data": "instance"}, "a mesh that others share takes no baked turn, and the tool says so"),
    ("raised", {"file": "linked library"}, "nor does one a library holds"),
    ("raised", {"held": "turning"}, "nor does one whose keys would turn it again"),
]

#: A keyed turn holds its poses at the keys.
BETWEEN = "between two keys a turn goes the way of its order, as in Maya"

#: Where the origin of the box is off its center, or the tool puts it there.
MOVES = ({"own": "pivot off"}, {"own": "frozen"}, {"mode": "world"}, {"mesh": "degenerate", "mode": "median"})
#: Of linked duplicates only one is given: the others get its origin, wherever it moves, their points held still.
ORIGIN = [
    ("others", {"data": "instance", **moves}, "one mesh has one origin, so its linked duplicates get the new one too")
    for moves in MOVES
]
#: What acts about the origin acts about the new one, as in Maya.
HELD = ("shape", {"held": "constrained"}, "a constraint places the origin, wherever it is")
SKINNED = ("deform", {"history": "skin", **HELD[1]}, "and the bones of its skin stay")
TURNED = ("motion", {"held": "turning"}, "a keyed turn is about the origin, wherever it is")
ABOUT = [
    (question, {**held, **moves}, reason)
    for question, held, reason in (HELD, SKINNED, TURNED)
    for moves in MOVES[: 4 if question == "motion" else 3]  # the last moves it by less than a shape may stray
]


@btk.CoreUtils.undoable
def _normals_of_a_twin(objects, space):
    """Each mesh given the normals of a copy in its place: it looks the same."""
    for obj in C._meshes(objects):
        twin, mesh = obj.copy(), obj.data.copy()
        twin.data = mesh
        bpy.context.scene.collection.objects.link(twin)
        C.transfer_normals([twin, obj], space)
        bpy.data.meshes.remove(mesh)


def _pivot_from_another(objects, **options):
    source = bpy.data.objects.new("source", None)
    source.location.x = 1 / bpy.context.scene.unit_settings.scale_length
    bpy.context.scene.collection.objects.link(source)
    done = X.transfer_pivot([source, *objects], **options)
    bpy.data.objects.remove(source)
    return done


def _smooth(objects):
    return E.apply_subdivision(E.set_subdivision(objects, viewport_levels=1))


@btk.CoreUtils.undoable
def _cut_a_corner(objects, **options):
    """Each mesh cut by one of its own size, on a corner of it."""
    for obj in E._meshes(objects):
        cutter = bpy.data.objects.new("cutter", bpy.data.objects["bystander"].data)
        bpy.context.scene.collection.objects.link(cutter)
        cutter.location = obj.matrix_world @ obj.data.vertices[0].co
        E.boolean_op([obj, cutter], **options)
        bpy.data.objects.remove(cutter)


TRIALS = [
    btk.Trial(X.freeze_transforms, keeps=["shape", "motion", "uvs", "surface", "deform"]),
    btk.Trial(X.restore_transforms, keeps=["shape", "motion", "uvs", "surface", "deform"]),
    btk.Trial(
        X.center_pivot,
        {"mode": ["object", "median", "world"]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=ORIGIN + ABOUT,
    ),
    btk.Trial(
        X.reset_pivot,
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=[fault for fault in ORIGIN + ABOUT if "own" in fault[1]],
    ),
    btk.Trial(
        _pivot_from_another,
        {"mirror": ["", "x"]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=[("others", {"data": "instance"}, ORIGIN[0][2]), HELD, SKINNED, TURNED],
        name="transfer_pivot",
    ),
    btk.Trial(X.world_align_pivot, keeps=["shape", "motion", "uvs", "surface", "deform"], known=SHARED),
    btk.Trial(
        X.drop_to_grid,
        {"align": ["Mid", "Min", "Max"], "origin": [False, True], "freeze_transforms": [False, True]},
        keeps=["uvs", "surface"],
    ),
    btk.Trial(
        X.set_rotate_order,
        {"order": "zyx"},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=[
            ("motion", {"held": "turning"}, BETWEEN),
            ("surface", {"held": "turning", "time": "7"}, BETWEEN),
            ("shape", {"held": "turning", "time": "7", "own": "pivot off"}, BETWEEN),
        ],
    ),
    btk.Trial(
        E.mirror,
        {"axis": ["x", "-z"], "pivot": ["object", "world", "center"], "mergeMode": [-1, 0, 1]},
        keeps=["motion"],
    ),
    btk.Trial(
        E.mirror_instance,
        {"axis": ["x", "-z"], "pivot": ["object", "world"]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
    ),
    btk.Trial(
        E.cut_along_axis,
        {"axis": ["x", "-z"], "amount": 3},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
    ),
    btk.Trial(
        E.cut_along_axis,
        {"pivot": ["center", "object"], "delete": True, "mirror": [False, True]},
        keeps=["motion"],
        name="cut_and_delete",
    ),
    btk.Trial(
        E.decimate,
        {"target": 60.0, "preserve_quads": [True, False]},
        keeps={"motion": None, "surface": ptk.SurfaceLimits(remade_lines=1.0, new=None), "deform": None},
        known=[
            ("alike", {"unit": "cm"}, "Blender's own Decimate picks among a flat face's equal edges by rounding"),
            ("surface", {"shading": "per face"}, "Blender's own Decimate holds no border between materials"),
            ("surface", {"mesh": "locked normals"}, "hard all over: the edges inside its flat sides go, others are hard"),
            ("surface", {"mesh": "degenerate"}, "beside a face of no width, Blender's own Decimate cuts a corner off"),
            ("surface", {"count": "two"}, "7 triangles cannot make a box: a corner goes, and the edges about it are others"),
        ],
    ),
    btk.Trial(
        E.separate_objects,
        {"by_material": [False, True]},
        keeps=["motion", "uvs", "surface", "deform"],
        depends=["shading"],
    ),
    btk.Trial(
        E.combine_objects,
        keeps=["uvs", "surface", "deform"],
        known=[("surface", {"mesh": "two uv sets", "count": "two"}, "a mesh has a color all over, or none")],
    ),
    btk.Trial(btk.NodeUtils.uninstance, keeps=["shape", "motion", "uvs", "surface", "deform"]),
    btk.Trial(
        btk.DuplicateLinear.duplicate_linear,
        {"num_copies": 2, "translate": (4, 0, 0), "instance": [True, False]},
        keeps=["shape", "uvs", "surface"],
        depends=["unit"],
    ),
    btk.Trial(btk.DuplicateRadial.duplicate_radial, {"num_copies": 3}, keeps=["shape", "uvs", "surface"]),
    btk.Trial(btk.DuplicateGrid.duplicate_grid, {"dimensions": (2, 1, 2)}, keeps=["shape", "uvs", "surface"]),
    btk.Trial(
        btk.TransformDiagnostics.fix_non_orthogonal_axes,
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=[
            (question, {"parent": "uneven group"}, "it takes away the shear, and what that did to the shape")
            for question in ("shape", "surface")
        ],
    ),
    btk.Trial(
        btk.AnimUtils.bake_keys,
        {"frame_range": (1, 10), "clear_constraints": [True, False]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
    ),
    btk.Trial(
        btk.AnimUtils.optimize_keys,
        {"simplify_keys": [False, True]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
    ),
    btk.Trial(E.dissolve_coplanar, keeps=["shape", "motion", "deform"]),
    btk.Trial(_smooth, keeps=["motion"], name="apply_subdivision"),
    btk.Trial(_cut_a_corner, {"operation": ["DIFFERENCE", "UNION"]}, keeps=["motion"], name="boolean_op"),
    btk.Trial(C.reverse_normals, keeps=["motion", "uvs", "deform"]),
    btk.Trial(C.average_normals, {"by_uv_shell": [False, True]}, keeps=["shape", "motion", "uvs", "deform"]),
    btk.Trial(C.set_edge_softness, {"soft": [True, False]}, keeps=["shape", "motion", "uvs", "deform"]),
    btk.Trial(
        C.toggle_normal_lock,
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        known=[("surface", {"mesh": "locked normals"}, "it is locked already: unlocked, it shows its faces' own normals")],
    ),
    btk.Trial(
        _normals_of_a_twin,
        {"space": ["world", "local", "component"]},
        keeps=["shape", "motion", "uvs", "surface", "deform"],
        name="transfer_normals",
    ),
]
