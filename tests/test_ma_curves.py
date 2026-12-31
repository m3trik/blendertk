"""blendertk curves test (``_curves.py``): every spline and every strand of hair is a curve of
the ``.ma`` that runs where Blender draws it, and is back as it was, twice.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_curves.py

Added: 2026-12-21.
"""

import itertools
import math
import os
import re
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.ma_file._curves import Curves, Line  # noqa: E402
from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_curves_")
PATH = [(0, 0, 0), (1, 2, 0), (3, 1, 1), (4, 0, 0), (6, 1, 0), (7, 3, 1), (8, 2, 2)]


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10


def add(name, data, at=(0, 0, 0)):
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = at
    bpy.context.view_layer.update()
    return obj


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path)
    return path


def land(path):
    fresh()
    MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)


def rounded(value):
    if isinstance(value, (list, tuple)):
        return [rounded(v) for v in value]
    if hasattr(value, "tolist"):
        return rounded(value.tolist())
    return round(value, 4) + 0.0 if isinstance(value, float) else value


def told(line):
    """A line as compared: what its kind reads of it."""
    held = {"kind": line.kind, "points": rounded(np.asarray(line.points)), "closed": bool(line.closed), "given": {k: rounded(list(v)) for k, v in line.given.items()}}
    if line.kind == "BEZIER":
        inner = [rounded(np.asarray(side)) for side in line.handles]
        if not line.closed:  # nothing is drawn by the handles past its ends
            inner = [inner[0][1:], inner[1][:-1]]
        held["handles"] = inner
    if line.kind == "NURBS":
        weights = None if line.weights is None or len(set(rounded(list(map(float, line.weights))))) < 2 else rounded(list(map(float, line.weights)))
        held.update(order=line.order, held=bool(line.held), stops=bool(line.stops), weights=weights)
    return held


def spline(data, kind, points, handles=None, weights=None, **options):
    line = data.splines.new(kind)
    if kind == "BEZIER":
        line.bezier_points.add(len(points) - 1)
        for held, at in zip(line.bezier_points, points):
            held.co, held.handle_left_type, held.handle_right_type = at, "AUTO", "AUTO"
    else:
        line.points.add(len(points) - 1)
        for index, (held, at) in enumerate(zip(line.points, points)):
            held.co = (*at, weights[index] if weights else 1.0)
    for option, value in options.items():
        setattr(line, option, value)
    return line


def drawn(obj):
    """The points Blender draws *obj*'s curve through, in the world."""
    held = obj.to_mesh()
    out = np.array([obj.matrix_world @ v.co for v in held.vertices])
    obj.to_mesh_clear()
    return out


def off(path, name, theirs, values=None):
    """How far what Blender draws stands from the curves *path* states for *name*, as *values* works
    them out."""
    values = values or ptk.MaEval(ptk.MaText.load(path))
    scene = values.scene
    walks = []
    for node in scene.nodes.values():
        if node.parents and scene.nodes[node.parents[0]].name == name and scene.is_a(node, "nurbsCurve"):
            held = ptk.MaCurveShape.of(values, node, "worldSpace")
            low, high = held.domain
            walks += [held.at(low + (high - low) * i / 24000) for i in range(24001)]
    walks = np.array(walks) / 100.0
    walks = np.column_stack([walks[:, 0], -walks[:, 2], walks[:, 1]])
    return float(ptk.RigVerify.worst(np.linalg.norm(walks - at, axis=1).min() for at in theirs))


def matched(name, was, now):
    check(name, was == now, [(a, b) for a, b in zip(was, now) if a != b] or (len(was), len(now)))


try:
    # ---- the splines of a Curve
    fresh()
    pull = [1, 0.4, 2, 1, 0.7, 1, 1]
    made = {
        "poly": lambda d: spline(d, "POLY", PATH),
        "polyLoop": lambda d: spline(d, "POLY", PATH, use_cyclic_u=True),
        "bezier": lambda d: spline(d, "BEZIER", PATH),
        "bezierLoop": lambda d: spline(d, "BEZIER", PATH, use_cyclic_u=True),
        "nurbs": lambda d: spline(d, "NURBS", PATH, order_u=4, use_endpoint_u=True),
        "loose": lambda d: spline(d, "NURBS", PATH, order_u=4, use_endpoint_u=False),
        "loop": lambda d: spline(d, "NURBS", PATH, order_u=4, use_cyclic_u=True),
        "weighed": lambda d: spline(d, "NURBS", PATH, weights=pull, order_u=3, use_endpoint_u=True),
        "stops": lambda d: spline(d, "NURBS", PATH, order_u=4, use_endpoint_u=True, use_bezier_u=True),
        "sixth": lambda d: spline(d, "NURBS", PATH, order_u=6, use_endpoint_u=True),
        "fifth": lambda d: spline(d, "NURBS", PATH, weights=pull, order_u=5, use_endpoint_u=True),
        "circle": lambda d: spline(d, "NURBS", PATH[:6], weights=pull[:6], order_u=3, use_cyclic_u=True, use_endpoint_u=True, use_bezier_u=True),
    }
    theirs = {}
    for name, make in made.items():
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        line = make(data)
        if name in ("poly", "bezier"):
            points = line.points if name == "poly" else line.bezier_points
            points[2].radius, points[3].tilt = 0.5, 0.25
        theirs[name] = drawn(add(name, data, (0, 0, 1)))
    twin = add("twin", bpy.data.curves["nurbs"], (0, 5, 0))
    was = {name: [told(line) for line in Curves.splines(bpy.data.objects[name].data)] for name in made}
    for lap in (1, 2):
        path = write(f"curves{lap}")
        apart = {name: off(path, name, theirs[name]) for name in made}
        check(f"lap {lap}: each runs where Blender draws it", ptk.RigVerify.worst(apart.values()) < 2e-3, apart)
        kinds = {n.name: n.type for n in ptk.MaText.load(path).nodes.values() if n.type.endswith("Curve")}
        check(f"lap {lap}: one drawn by handles is Maya's own such curve", (kinds["bezierShape"], kinds["nurbsShape"]) == ("bezierCurve", "nurbsCurve"), kinds)
        land(path)
        for name in made:
            obj = bpy.data.objects[name]
            held = [told(line) for line in Curves.splines(obj.data)]
            matched(f"lap {lap}: {name} is as it was", was[name], held)
        check(f"lap {lap}: two objects of one curve still share it", bpy.data.objects["twin"].data == bpy.data.objects["nurbs"].data)

    # ---- every way a NURBS spline is switched
    def holds(shape):
        """Whether Maya has such a curve: no knot said more often than its degree, a length to its first
        and to its last span (else ``cmds.curve`` says it is no valid one)."""
        knots, degree = shape.knots, shape.degree
        return max(map(knots.count, knots)) <= degree and knots[degree - 1] < knots[degree] and knots[-degree - 1] < knots[-degree]

    fresh()
    rng = np.random.default_rng(3)
    worst, none, shape = {}, [], None
    for order, count, closed, held, stops in itertools.product(range(2, 7), range(2, 9), (False, True), (False, True), (False, True)):
        case = f"order {order} of {count}{' closed' * closed}{' held' * held}{' stops' * stops}"
        rows = (rng.random((count, 3)) * 3).tolist()
        degree = min(order, count) - 1  # Blender draws no more orders than it has points
        if stops and (count <= order and not held or closed and count % degree):
            degree = 1  # and straight from point to point where they make up no Bezier
        now = []
        for lap in range(2):
            data = bpy.data.curves.new("each", "CURVE")
            if lap:
                data = Curves.make_splines("each", [Curves.line(shape)])
            else:
                spline(data, "NURBS", rows, weights=rng.choice([1.0, 0.7, 2.0], count).tolist(), order_u=order, use_cyclic_u=closed, use_endpoint_u=held, use_bezier_u=stops)
            data.dimensions, data.resolution_u = "3D", 8
            now.append(drawn(add("each", data)))
            shape = Curves.shape(Curves.splines(data)[0])
            none += [] if holds(shape) and shape.degree == degree else [(case, shape.degree, shape.knots)]
            low, high = shape.domain
            walk = np.array([shape.at(low + (high - low) * i / 1200) for i in range(1201)])
            apart = float(ptk.RigVerify.worst(np.linalg.norm(walk - at, axis=1).min() for at in now[lap]))
            worst[case] = ptk.RigVerify.worst((worst.get(case, 0.0), apart, float(np.linalg.norm(walk[0] - now[lap][0]))))
    # a walk's steps are up to 0.02 apart, and a curve of other knots stands 0.2 off
    check("a NURBS curve runs where Blender draws it, however it is switched, and again as it returns", ptk.RigVerify.worst(worst.values()) < 0.05, {k: v for k, v in worst.items() if v >= 0.05})

    check("and is one Maya has", not none, (len(none), none[:3]))

    # ---- one that comes round on fewer points than Blender's takes
    fresh()
    apart = {}
    for degree, count in ((3, 2), (3, 3), (5, 4), (3, 4)):
        short = ptk.MaCurveShape.even(degree, [tuple(map(float, p)) for p in PATH[:count]], closed=True)
        obj = add("short", Curves.make_splines("short", [Curves.line(short)]))
        obj.data.resolution_u = 32
        bpy.context.view_layer.update()
        walk = np.array([short.at(count * i / 24000) for i in range(24001)])
        apart[degree, count] = float(ptk.RigVerify.worst(np.linalg.norm(walk - at, axis=1).min() for at in drawn(obj)))
    check("a curve that comes round on few points runs where Maya draws it", max(apart.values()) < 2e-3, apart)

    # ---- what moves a closed one names each of its points once: Maya has the first few there again,
    # ---- which go with them, a target counts one it names there twice, and a cluster takes too many
    fresh()
    moved = {}
    for name, count, order, hold, keys in (("keyed", 6, 4, (), (1, 4)), ("part", 4, 4, (0, 1), ()), ("both", 4, 4, (1,), (0, 3)), ("low", 3, 3, (0,), (1,))):
        data = bpy.data.curves.new(name, "CURVE")
        spline(data, "NURBS", PATH[:count], order_u=order, use_cyclic_u=True)
        moved[name] = (data, hold, keys, {*hold, *keys})
    SHORT = ptk.MaCurveShape.even(3, [tuple(map(float, p)) for p in PATH[:3]], closed=True)
    for name, hold, keys, own in (("few", (0, 1, 3, 4), (), {0, 1}), ("fewer", (), (2, 5), {2}), ("torn", (3,), (), {3})):  # each point there again is one of its own there
        moved[name] = (Curves.make_splines(name, [Curves.line(SHORT)]), hold, keys, own)
    for at, (name, (data, hold, keys, _own)) in enumerate(moved.items()):
        data.dimensions, data.resolution_u = "3D", 24
        obj = add(name, data, (0, 5 * at, 0))
        if keys:
            obj.shape_key_add(name="Basis")
            key = obj.shape_key_add(name="up", from_mix=False)
            for point in keys:
                key.data[point].co.z += 1.5
            for frame, value in ((1, 0.0), (10, 1.0)):
                key.value = value
                key.keyframe_insert("value", frame=frame)
            data.shape_keys.name = f"{name}_keys"
        if hold:
            hook, handle = obj.modifiers.new("hook", "HOOK"), add(f"{name}_hook", None, obj.location)
            hook.object, hook.matrix_inverse = handle, handle.matrix_world.inverted() @ obj.matrix_world
            hook.vertex_indices_set(hold)
            for frame, z in ((1, 0.0), (10, 2.0)):
                handle.location.z = z
                handle.keyframe_insert("location", index=2, frame=frame)
    seen = {}
    for frame in (1, 10):
        bpy.context.scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        seen[frame] = {name: drawn(bpy.data.objects[name].evaluated_get(graph)) for name in moved}
    path = write("closed")
    scene, named, wants, apart = ptk.MaText.load(path), {}, {}, {}
    values = ptk.MaEval(scene)
    for name, (_data, _hold, _keys, own) in moved.items():
        said = [
            word
            for node in scene.nodes.values()
            if node.name.startswith(f"{name}Shape") or node.name == f"{name}_keys"
            for plug, value in node.values.items()
            if plug.endswith(("componentTagContents", "inputComponentsTarget"))
            for word in value[1]
        ]
        spans = [re.fullmatch(r"cv\[(\d+)(?::(\d+))?\]", word) for word in said if word.startswith("cv")]
        shape = next(node for node in scene.nodes.values() if node.name == f"{name}Shape")
        named[name] = (ptk.MaCurveShape.of(values, shape).form, sorted({at for span in spans for at in range(int(span[1]), int(span[2] or span[1]) + 1)}))
        wants[name] = (0 if name == "torn" else 2, sorted(own))
    check("what moves a closed curve names each of its points once", named == wants, (named, wants))
    for frame, rows in seen.items():
        values.go(frame)
        for name, points in rows.items():
            apart[name] = max(apart.get(name, 0.0), off(path, name, points, values))
    check("and it runs where Blender draws it, as that plays", max(apart.values()) < 2e-3 and all(np.abs(seen[1][name] - seen[10][name]).max() > 0.2 for name in moved), apart)

    # ---- uneven knots, which Blender has no word for
    fresh()
    uneven = ptk.MaCurveShape(3, 0, [0, 0, 0, 0.3, 1.7, 1.7, 4, 4, 4], [tuple(map(float, p)) for p in PATH])
    obj = add("uneven", Curves.make_splines("uneven", [Curves.line(uneven)]))
    bpy.context.view_layer.update()
    obj.data.resolution_u = 32
    walk = np.array([uneven.at(4 * i / 24000) for i in range(24001)])
    apart = float(ptk.RigVerify.worst(np.linalg.norm(walk - at, axis=1).min() for at in drawn(obj)))
    check("a curve of uneven knots runs where Maya draws it", apart < 2e-3, apart)

    # ---- points a hook holds in part, on a curve that stands still
    # Bug, fixed 2026-12-29: the file says a size as a person types it (1.2) and said where the cluster was bound
    # by the single that holds it (1.2000000477): read again, the curve had gone from there, and lost its hook.
    fresh()
    placed = {"far": ((24.7, 3.3, 1.1), 0.0), "turned": ((3.3, 24.7, 1.1), 0.7)}
    for name, (at, turn) in placed.items():
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        spline(data, "NURBS", [(0.5 * i, 0.1 * i, 0.0) for i in range(5)], order_u=4, use_endpoint_u=True)
        obj, by = add(name, data, at), add(f"{name}_by", None, at)
        obj.scale, obj.rotation_euler = (1.2,) * 3, (0.3 * turn, turn, 0.2 * turn)
        hook = obj.modifiers.new("Hook", "HOOK")
        hook.object, hook.strength, hook.falloff_type = by, 0.5, "NONE"
        bpy.context.view_layer.update()
        hook.vertex_indices_set([3, 4])
        hook.matrix_inverse = by.matrix_world.inverted() @ obj.matrix_world
        for frame, up in ((1, 0.0), (10, 0.5)):
            by.location.z = at[2] + up
            by.keyframe_insert("location", index=2, frame=frame)

    def bent(name):
        bpy.context.scene.frame_set(10)
        return drawn(bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get()))

    was = {name: bent(name) for name in placed}
    for lap in (1, 2):
        land(write(f"held_in_part{lap}"))
        for name in placed:
            now, kinds = bent(name), [modifier.type for modifier in bpy.data.objects[name].modifiers]
            check(f"lap {lap}: a curve sized 1.2, {name}, has its hook", kinds == ["HOOK"], kinds)
            apart = float(np.abs(now - was[name]).max()) if now.shape == was[name].shape else np.inf
            check(f"lap {lap}: and it holds a point of {name} by half, as it did", apart < 1e-4, apart)

    # ---- hair
    fresh()
    skin = add("skin", bpy.data.meshes.new("skin"))
    skin.data.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    skin.data.uv_layers.new(name="roots")
    red = bpy.data.materials.new("red")
    path3 = [tuple(v * 0.1 for v in p) for p in PATH]

    def rows(count, start=0.0):
        return np.array([(x + start, y, z) for x, y, z in path3[:count]], "f8")

    side = np.array([(0.02, 0.01, 0.0)])
    grown = {
        "smooth": [
            Line("CATMULL_ROM", rows(5), given={"radius": [0.002], Curves.ROOT: (0.25, 0.5, 0.0)}),
            Line("CATMULL_ROM", rows(2, 1), given={"radius": [0.004], Curves.ROOT: (0.75, 0.5, 0.0)}),
        ],
        "tapered": [Line("CATMULL_ROM", rows(4), given={"radius": [0.004, 0.003, 0.002, 0.001]}), Line("CATMULL_ROM", rows(5, 1), True, given={"radius": [0.004]})],
        "mixed": [
            Line("POLY", rows(3), given={"radius": [0.002]}),
            Line("BEZIER", rows(3, 1), handles=(rows(3, 1) - side, rows(3, 1) + side), given={"radius": [0.002]}),
            Line("NURBS", rows(6, 2), order=4, weights=np.array([1, 0.5, 1, 2, 1, 1.0]), given={"radius": [0.002]}),
        ],
    }
    for name, held in grown.items():
        obj = add(name, Curves.make_strands(name, held), (0, 0, 1))
        obj.data["braided"] = 3
    hair = bpy.data.objects["smooth"].data
    hair.surface, hair.surface_uv_map = skin, "roots"
    hair.materials.append(red)
    was = {name: [told(line) for line in Curves.strands(bpy.data.objects[name].data)] for name in grown}
    asked = {name: [told(line) for line in held] for name, held in grown.items()}
    matched("Blender holds each strand as it was made", [line["points"] for name in grown for line in asked[name]], [line["points"] for name in grown for line in was[name]])

    # Blender's own handles of a smooth strand are the ones it is stated by.
    turned = bpy.data.objects["smooth"].copy()
    turned.data = hair.copy()
    bpy.context.collection.objects.link(turned)
    tree = bpy.data.node_groups.new("beziers", "GeometryNodeTree")
    for way in ("INPUT", "OUTPUT"):
        tree.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
    kind, into, out = (tree.nodes.new(word) for word in ("GeometryNodeCurveSplineType", "NodeGroupInput", "NodeGroupOutput"))
    kind.spline_type = "BEZIER"
    tree.links.new(into.outputs[0], kind.inputs[0])
    tree.links.new(kind.outputs[0], out.inputs[0])
    turned.modifiers.new("beziers", "NODES").node_group = tree
    bpy.context.view_layer.update()
    evaluated = turned.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    blenders = Curves.strands(evaluated.curves)
    apart = ptk.RigVerify.worst(
        float(np.abs(np.array(Curves.shape(mine).points) - np.array(Curves.shape(theirs).points)).max())
        for mine, theirs in zip(grown["smooth"], blenders)
    )
    check("a smooth strand's handles are Blender's own", blenders[0].kind == "BEZIER" and apart < 1e-6, (blenders[0].kind, apart))
    bpy.data.objects.remove(turned)

    # Hair that moves as the scene plays is stated as it stands at its first frame, and named; what stands still is not.
    slide = bpy.data.node_groups.new("slide", "GeometryNodeTree")
    for way in ("INPUT", "OUTPUT"):
        slide.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
    into, out, move, clock = (slide.nodes.new(word) for word in ("NodeGroupInput", "NodeGroupOutput", "GeometryNodeTransform", "GeometryNodeInputSceneTime"))
    slide.links.new(into.outputs[0], move.inputs[0])
    slide.links.new(clock.outputs["Seconds"], move.inputs["Translation"])
    slide.links.new(move.outputs[0], out.inputs[0])
    blown, rough = (add(name, hair.copy()) for name in ("blown", "rough"))
    blown.modifiers.new("slide", "NODES").node_group = slide
    rough.modifiers.new("beziers", "NODES").node_group = tree
    stating = MaStating([blown, rough], span=(1, 10))
    stating.state()
    said = [notice.partition(")")[0] for notice in stating.notices if "hair" in notice]
    check("hair is said to land shaped, and to stand still where it moves", said == ["2 hairs (blown, rough", "1 hair (blown"], stating.notices)
    for obj in (blown, rough):
        bpy.data.objects.remove(obj)

    for lap in (1, 2):
        path = write(f"hair{lap}")
        scene = ptk.MaText.load(path)
        values = ptk.MaEval(scene)
        shapes = [n for n in scene.nodes.values() if n.parents and scene.nodes[n.parents[0]].name == "smooth" and scene.is_a(n, "nurbsCurve")]
        widths = [round(values.number(n, "aiCurveWidth"), 6) for n in shapes]
        shaders = {values.source(n, "aiCurveShader")[0].name for n in shapes}
        check(f"lap {lap}: each strand is a curve Arnold renders, as thick, in its material", (len(shapes), shaders) == (2, {"red"}) and math.isclose(widths[1], 2 * widths[0]), (widths, shaders))
        land(path)
        for name in grown:
            obj = bpy.data.objects[name]
            check(f"lap {lap}: {name} is hair", obj.type == "CURVES", obj.type)
            if obj.type == "CURVES":
                matched(f"lap {lap}: {name} is as it was", was[name], [told(line) for line in Curves.strands(obj.data)])
                check(f"lap {lap}: {name} keeps what it was given", dict(obj.data.items()) == {"braided": 3}, dict(obj.data.items()))
        hair = bpy.data.objects["smooth"].data
        grows = hair.surface.name if hair.surface else None, hair.surface_uv_map, [m.name for m in hair.materials]
        check(f"lap {lap}: it grows from its skin, in its material", grows == ("skin", "roots", ["red"]), grows)
        check(f"lap {lap}: nothing else is made", sorted(o.name for o in bpy.data.objects) == ["mixed", "skin", "smooth", "tapered"], [o.name for o in bpy.data.objects])

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    keep = os.environ.get("BTK_KEEP")
    if keep:
        shutil.copytree(tmp, keep, dirs_exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
