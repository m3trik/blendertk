"""States a scene can hold an object in, put on it for a test, what a tool says of it, and a part to
reduce with what is off it then.

Import it inside Blender, with this folder on ``sys.path``.
"""

import contextlib
import io
import math
from unittest import mock

import bpy
import numpy as np

import blendertk as btk
import pythontk as ptk


def put_away(objects, kind="excluded"):
    """Put *objects* away, by *kind*: ``"hidden"`` (the eye), ``"hide_viewport"``, or a collection of their
    own that is ``"not selectable"`` or ``"excluded"`` from the view layer."""
    objects = ptk.make_iterable(objects)
    if kind in ("hidden", "hide_viewport"):
        for obj in objects:
            obj.hide_set(True) if kind == "hidden" else setattr(obj, "hide_viewport", True)
        return
    away = bpy.data.collections.new("away")
    bpy.context.scene.collection.children.link(away)
    for obj in objects:
        for home in list(obj.users_collection):
            home.objects.unlink(obj)
        away.objects.link(obj)
    away.hide_select = kind == "not selectable"
    bpy.context.view_layer.layer_collection.children[away.name].exclude = kind == "excluded"


def held_hidden(obj):
    """*obj*, hidden by a driver: a tool shows it for as long as it works on it."""
    obj.driver_add("hide_viewport").driver.expression = "1"
    bpy.context.view_layer.update()
    return obj


@contextlib.contextmanager
def out_of_reach(obj):
    """While the block runs, nothing can select *obj*, shown or not."""
    select = btk.CoreUtils.select
    with mock.patch.object(
        btk.CoreUtils, "select", side_effect=lambda objects, *args, **kwargs: select([o for o in objects if o != obj], *args, **kwargs)
    ):
        yield obj


def linked(obj, override=False):
    """*obj* in a file of its own, linked here in its place; with *override*, as a library override."""
    path = ptk.TempArtifacts("linked_test", policy="session").path(extension=".blend")
    name = obj.name
    bpy.data.libraries.write(path, {obj})
    bpy.data.objects.remove(obj)
    with bpy.data.libraries.load(path, link=True) as (_, wanted):
        wanted.objects = [name]
    obj = wanted.objects[0]
    bpy.context.scene.collection.objects.link(obj)
    if override:
        obj = obj.override_create(remap_local_usages=True)
    bpy.context.view_layer.update()
    return obj


def _constrained(kind, **settings):
    """Puts a constraint of *kind* on an object, to a target of its own that is turned and sized."""

    def hold(obj):
        constraint = obj.constraints.new(kind)
        if hasattr(constraint, "target"):
            constraint.target = target = bpy.data.objects.new("target", None)
            target.location, target.rotation_euler, target.scale = (5, 4, 6), (0, 0, 0.7), (2, 1, 1)
            bpy.context.scene.collection.objects.link(target)
        for name, value in settings.items():
            setattr(constraint, name, value)
        bpy.context.view_layer.update()

    return hold


def _keyed(path, first, last, strip=False):
    """Keys *path* of an object over frames 1 to 10, played by its NLA with *strip*."""

    def hold(obj):
        for frame, value in ((10, last), (1, first)):
            setattr(obj, path, value)
            obj.keyframe_insert(path, frame=frame)
        motion = obj.animation_data
        if strip:
            motion.nla_tracks.new().strips.new("strip", 1, motion.action)
            motion.action = None
        bpy.context.view_layer.update()

    return hold


def _driven_size(obj):
    obj.driver_add("scale", 0).driver.expression = "1 + frame / 10"
    bpy.context.view_layer.update()


#: What acts about the origin of an object, each a function that puts it on one: moved, its points would move.
PLAYS_ABOUT_ITS_ORIGIN = {
    "a Copy Location": _constrained("COPY_LOCATION"),
    "a Copy Rotation": _constrained("COPY_ROTATION"),
    "a Copy Scale": _constrained("COPY_SCALE"),
    "a Limit Scale": _constrained("LIMIT_SCALE", use_max_x=True, max_x=0.5),
    "a Track To": _constrained("TRACK_TO"),
    "a Locked Track": _constrained("LOCKED_TRACK"),
    "a Damped Track": _constrained("DAMPED_TRACK"),
    "a keyed turn": _keyed("rotation_euler", (0, 0, 0), (0, 0, 1.5)),
    "a turn of its NLA": _keyed("rotation_euler", (0, 0, 0), (0, 0, 1.5), strip=True),
    "a driven size": _driven_size,
}
#: What does not: the origin of such an object can move with its points in place.
PLAYS_OTHERWISE = {
    "a Child Of": _constrained("CHILD_OF"),
    "a keyed location": _keyed("location", (2, 0, 0), (2, 5, 0)),
    "a keyed turn that is still": _keyed("rotation_euler", (0, 0, 0), (0, 0, 0)),
}


def tried(tool, *args):
    """What *tool* printed, or ``"raised ..."``."""
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            tool(*args)
    except Exception as error:
        return f"raised {type(error).__name__}: {error}"
    return said.getvalue()


def gridded_drum(name="drum", sides=64):
    """A drum in a fine grid, shaded smooth, its two rims alone marked sharp."""
    line = [(r, 1.0) for r in (0.25, 0.5, 0.75)] + [(1.0, 1.0 - 0.4 * k) for k in range(6)]
    line += [(r, -1.0) for r in (0.75, 0.5, 0.25)]
    turns = [2 * math.pi * k / sides for k in range(sides)]
    points = [(r * math.cos(turn), r * math.sin(turn), z) for r, z in line for turn in turns]
    top, foot = len(points), len(points) + 1
    after = [(k, (k + 1) % sides) for k in range(sides)]
    faces = [(sides * ring + a, sides * (ring + 1) + a, sides * (ring + 1) + b, sides * ring + b)
             for ring in range(len(line) - 1) for a, b in after]
    last = sides * (len(line) - 1)
    faces += [(top, a, b) for a, b in after] + [(foot, last + b, last + a) for a, b in after]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points + [(0, 0, 1.0), (0, 0, -1.0)], [], faces)
    mesh.shade_smooth()
    for edge in mesh.edges:
        ring = {vertex // sides for vertex in edge.vertices}
        edge.use_edge_sharp = ring in ({3}, {8})
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def look_off(obj, was):
    """How much of *obj* is off what it *was* (its ``ptk.SurfaceCheck``), in percent: its hard edges lost,
    its soft ones made hard, and its surface shaded otherwise."""
    import blendertk as btk

    report = btk.Components.compare_surface([obj], was, ptk.SurfaceLimits(remade_lines=0.0, new=None))
    (hard,) = report.lines
    return hard.lost_share, hard.new_share, sum(s.share for s in report.strays if s.kind == "normals")


def scene_stands():
    """How the scene's own objects stand, by the name of each and what of it: what an undo has to give back. A
    linked one is a file's, held for a while."""

    def rounded(rows):
        return tuple(round(value, 4) + 0.0 for row in rows for value in row)

    def said(held):
        return sorted(f"{k}={v}" for k, v in held.items() if isinstance(v, (int, float, str)))

    stands = {}
    for obj in (o for o in bpy.data.objects if o.library is None):
        motion = obj.animation_data
        action = motion and motion.action
        bags = action.layers[0].strips[0].channelbags if action and action.layers else ()
        stands[obj.name, "parent"] = obj.parent and (obj.parent.name, obj.parent_type, obj.parent_bone)
        stands[obj.name, "place"] = rounded(obj.matrix_basis)
        stands[obj.name, "properties"] = said(obj)
        stands[obj.name, "data"] = obj.data and obj.data.name
        stands[obj.name, "vertices"] = len(obj.data.vertices) if obj.type == "MESH" else None
        stands[obj.name, "drivers"] = len(motion.drivers) if motion else 0
        stands[obj.name, "keys"] = sorted((c.data_path, c.array_index, len(c.keyframe_points)) for bag in bags for c in bag.fcurves)
        for bone in obj.pose.bones if obj.pose else ():
            held = [(c.name, c.influence) for c in bone.constraints]
            stands[obj.name, bone.name] = (rounded(bone.matrix_basis), held, said(bone))
    return stands


def scene_holds():
    """All the open file holds, by where: each value of each data-block (its name, what it plays and wears, each
    switch of the view layers, the clock), and what Blender keeps beside them: the mode, and what is active,
    selected and shown. What a tool that reads a scene, or one whose work failed, has to leave as it was."""
    layer, found, seen = bpy.context.view_layer, {}, set()

    def told(value):
        """*value* as text, a number to the six digits Blender keeps of one a driver or a key gives."""
        value = getattr(value, "name_full", None) or getattr(value, "to_dict", getattr(value, "to_list", lambda: value))()
        try:
            return " ".join(f"{number + 0.0:.6g}" for number in np.ravel(value))  # no zero below zero
        except (TypeError, ValueError):  # no number
            return str(value)

    def read(where, held):
        if (key := (type(held).__name__, held.as_pointer())) in seen:
            return
        seen.add(key)
        if isinstance(held, (bpy.types.ID, bpy.types.Bone, bpy.types.PoseBone)):
            found[where, "own"] = sorted((name, told(value)) for name, value in held.items())
        for name, prop in held.bl_rna.properties.items():
            try:
                value = getattr(held, name)
            except Exception:  # one Blender tells of others of its kind alone
                continue
            if name in ("rna_type", "depsgraph", "storage_type", "session_uid"):  # what Blender works out, and how it keeps it
                continue
            if prop.type == "COLLECTION":
                rows = list(value)
                found[where, name] = [row.name_full if isinstance(row, bpy.types.ID) else type(row).__name__ for row in rows]
                rows = [(f"{where}.{name}[{at}]", row) for at, row in enumerate(rows) if row is not None and not isinstance(row, bpy.types.ID)]
            elif prop.type == "POINTER" and value is not None:
                rows = [(f"{where}.{name}", value)] if not isinstance(value, bpy.types.ID) or value.is_embedded_data else []
                found[where, name] = getattr(value, "name_full", type(value).__name__)
            else:
                rows, found[where, name] = [], told(value)
            for at, row in rows:
                read(at, row)

    layer.update()
    for held in bpy.data.user_map():
        if held.id_type not in ("WINDOWMANAGER", "SCREEN", "WORKSPACE", "BRUSH"):
            read(f"{held.id_type} {held.name_full}", held)
    found["mode"], found["active"] = bpy.context.mode, layer.objects.active and layer.objects.active.name_full
    for asked in ("select_get", "hide_get", "visible_get"):
        found[asked] = sorted(obj.name_full for obj in layer.objects if getattr(obj, asked)())
    return found


def what_differs(was, now):
    """Each thing of *was*, a scene as :func:`scene_holds` or :func:`scene_stands` tells it, that is not so *now*."""
    return [f"{key}: {now.get(key)} for {was.get(key)}" for key in {**was, **now} if was.get(key) != now.get(key)]


def undone_in_sculpt_mode(tool, select=None, window=False):
    """What one undo, then a redo, of *tool* get wrong when it is run while a mesh beside the scene's own is in
    Sculpt Mode, a stroke in; ``""`` for nothing. A step Blender takes there holds the sculpted mesh alone.

    Parameters:
        tool: Called with nothing, as from a panel: with no window in context.
        select: The names of the objects to be selected then (default: the sculpted mesh).
        window: Leave the window in context, as an operator has it.
    """
    grid = bpy.data.meshes.new("sculpted")
    grid.from_pydata([(9, 9, 0), (10, 9, 0), (10, 10, 0), (9, 10, 0)], [], [(0, 1, 2, 3)])
    sculpted = bpy.data.objects.new("sculpted", grid)
    layer = bpy.context.view_layer
    bpy.context.scene.collection.objects.link(sculpted)
    layer.update()
    for obj in layer.objects:
        obj.select_set(obj.name in (select or ["sculpted"]))
    layer.objects.active = sculpted
    bpy.ops.ed.undo_push(message="as it was")
    bpy.ops.object.mode_set("EXEC_DEFAULT", True, mode="SCULPT")
    bpy.ops.sculpt.mesh_filter("EXEC_DEFAULT", True, type="INFLATE", strength=1.0)

    def now():
        mesh = bpy.data.objects["sculpted"].data
        return {**scene_stands(), ("sculpted", "stroke"): round(mesh.vertices[0].co.z, 3)}

    was = now()
    with bpy.context.temp_override(window=bpy.context.window if window else None):
        tool()
    done = now()
    bpy.ops.ed.undo()
    undone, mode = now(), bpy.data.objects["sculpted"].mode
    bpy.ops.ed.redo()
    redone = now()

    faults = ["it changed nothing"] if done == was else []
    faults += [f"undone, {fault}" for fault in what_differs(was, undone)] + [f"redone, {fault}" for fault in what_differs(done, redone)]
    faults += [] if mode == "SCULPT" else [f"undone, the mesh is in {mode}"]
    active = bpy.context.view_layer.objects.active
    if active and active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.data.objects.remove(bpy.data.objects["sculpted"])
    return "; ".join(faults)[:900]
