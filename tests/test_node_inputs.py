# coding=utf-8
"""What a Geometry Nodes modifier gives its group, read, set, driven and keyed by one class
(``NodeInputs``) on every Blender supported: 5.2 moved these from properties of the modifier to
typed ones of its own, their data paths with them.

Run: blender -b --factory-startup --python blendertk/tests/test_node_inputs.py
"""

import ctypes
import os
import sys
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


try:
    import bpy

    from blendertk.node_utils._node_groups import NodeGroup, NodeInputs

    bpy.ops.wm.read_factory_settings(use_empty=True)

    #: Moves each point by *share* of *by*, and joins the mesh of *with*.
    def moved(w):
        there = w.node("GeometryNodeObjectInfo", w.given["with"])
        w.put(w.each("MULTIPLY", w.given["by"], w.three(*[w.given["share"]] * 3)), "Offset")
        place = next(node for node in w.tree.nodes if node.bl_idname == "GeometryNodeSetPosition")
        join = w.tree.nodes.new("GeometryNodeJoinGeometry")
        for feed in (place.outputs[0], there.node.outputs["Geometry"]):
            w.tree.links.new(feed, join.inputs[0])
        w.tree.links.new(join.outputs[0], next(node for node in w.tree.nodes if node.bl_idname == "NodeGroupOutput").inputs[0])

    MOVED = NodeGroup(
        "moved",
        [
            ("share", "NodeSocketFloat", 1.0),
            ("by", "NodeSocketVector", (0.0, 0.0, 0.0)),
            ("with", "NodeSocketObject", None),
            ("on", "NodeSocketBool", True),
            ("times", "NodeSocketInt", 3),
            ("called", "NodeSocketString", "a"),
        ],
        moved,
    )

    def made(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def height(obj):
        bpy.context.view_layer.update()
        return round(max(vertex.co.z for vertex in obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices), 5)

    host, other = made("host"), made("other")
    modifier = MOVED.wear(host, 'its "own"', {"by": (0.0, 0.0, 2.0), "with": other})
    inputs, keys = NodeInputs(modifier), NodeGroup.sockets(modifier.node_group)

    check("a group is worn with its settings", height(host) == 2.0, height(host))
    check("an input is read by its name", (inputs["share"], list(inputs["by"]), inputs["with"]) == (1.0, [0.0, 0.0, 2.0], other), dict(inputs))
    check("or by its key", (inputs[keys["times"]], inputs[keys["on"]], inputs[keys["called"]]) == (3, True, "a"), dict(inputs))
    inputs["share"], inputs[keys["times"]], inputs["on"], inputs["called"] = 0.5, 4, False, "b"
    check("each is set the same way", (inputs["share"], inputs["times"], bool(inputs["on"]), inputs["called"]) == (0.5, 4, False, "b"), dict(inputs))
    check("and the mesh follows, told of nothing else", height(host) == 1.0, height(host))
    inputs["with"] = None
    check("an object is taken off", inputs["with"] is None and inputs.get("with", host) is None, inputs["with"])
    inputs["with"] = other
    check("what holds a value is listed by its key, the mesh is none", set(inputs) == {key for name, key in keys.items() if name != "Geometry"} and len(inputs) == 6, list(inputs))
    check("no other name is one", inputs.get("nothing") is None and "nothing" not in inputs and "Geometry" not in inputs and "by" in inputs)
    try:
        inputs["nothing"] = 1.0
        raised = False
    except KeyError:
        raised = True
    check("and none is made by setting it", raised and "nothing" not in modifier.node_group.interface.items_tree)

    path = inputs.path("share")
    check("its path leads to it, by its name or its key", path == inputs.path(keys["share"]) == MOVED.path(modifier, "share") and host.path_resolve(path) == 0.5, path)
    check("the modifier's own name is escaped in it", path.startswith('modifiers["its \\"own\\""]'), path)
    curve = host.driver_add(path)
    curve.driver.expression = "0.25"
    check("a driver on that path moves the mesh", curve.data_path == path and height(host) == 0.5, (curve.data_path, height(host)))
    check("and is found by the input's path", {inputs.path(key): key for key in inputs}.get(curve.data_path) == keys["share"])
    host.driver_remove(path)
    inputs["share"] = 1.0
    host.keyframe_insert(path, frame=1)
    inputs["share"] = 3.0
    host.keyframe_insert(path, frame=11)
    bpy.context.scene.frame_set(1)
    first = height(host)
    bpy.context.scene.frame_set(11)
    check("keys play it", (first, height(host)) == (2.0, 6.0), (first, height(host)))
    host.animation_data_clear()
    inputs["share"] = 1.0

    check("one value for all is of no attribute", inputs.attribute("share") == "")
    host.vertex_groups.new(name="some").add([0, 1, 2], 0.25, "REPLACE")
    inputs.take("share", "some")
    check("an input takes each point's own of an attribute", inputs.attribute("share") == inputs.attribute(keys["share"]) == "some" and height(host) == 0.5, (inputs.attribute("share"), height(host)))
    check("no other does", {inputs.attribute(key) for key in inputs} == {"", "some"} and inputs.attribute("with") == "")
    check("the objects whose mesh it reads are told", list(NodeGroup.surfaces(modifier)) == [other], list(NodeGroup.surfaces(modifier)))
    twin = host.copy()
    bpy.context.scene.collection.objects.link(twin)
    check("a copy keeps what it was given", dict(NodeInputs(twin.modifiers[0])).keys() == dict(inputs).keys() and NodeInputs(twin.modifiers[0])["with"] == other and height(twin) == 0.5)

    # Bug, fixed 2026-12-29: a scene of 65 rivets read what their one group computes 649 times.
    times, read = [], NodeGroup._said.__func__
    NodeGroup._said = classmethod(lambda cls, tree: times.append(tree.name) or read(cls, tree))
    with NodeGroup.unchanged():
        held = [MOVED.worn(modifier) for _ in range(3)]
    check("while no group is changed one is read once", held == [True] * 3 and len(times) == len(set(times)), (held, times))  # and the one it is held against
    next(node for node in modifier.node_group.nodes if node.bl_idname == "ShaderNodeVectorMath").operation = "ADD"
    check("and again after, as a person may have changed it", not MOVED.worn(modifier) and times.count(modifier.node_group.name) == 2, times)
    next(node for node in modifier.node_group.nodes if node.bl_idname == "ShaderNodeVectorMath").operation = "MULTIPLY"
    check("one put back as it was is one again", MOVED.worn(modifier))
    # Bug, fixed 2026-12-30: a group a person keyed a value of was ours on the frames that is as it was made.
    next(node for node in modifier.node_group.nodes if node.bl_idname == "GeometryNodeSetPosition").inputs["Selection"].keyframe_insert("default_value", frame=1)
    check("one that plays is a person's, whatever the frame", not MOVED.worn(modifier))

    # Bug: what a group computes was asked of each node that feeds another without end where links go round.
    def looped(kind):
        """A group whose links go round: through two nodes, from one to itself, by a zone's own pair."""
        tree = bpy.data.node_groups.new(kind, "GeometryNodeTree")
        tree.interface.new_socket("out", in_out="OUTPUT", socket_type="NodeSocketFloat" if kind != "zone" else "NodeSocketGeometry")
        out = tree.nodes.new("NodeGroupOutput")
        if kind == "zone":
            first, last, one = (tree.nodes.new(f"GeometryNode{word}") for word in ("SimulationInput", "SimulationOutput", "SetPosition"))
            first.pair_with_output(last)
            pairs = [(last.outputs["Geometry"], one.inputs[0]), (one.outputs[0], first.inputs["Geometry"])]
        else:
            one = tree.nodes.new("ShaderNodeMath")
            other_ = tree.nodes.new("ShaderNodeMath") if kind == "two" else one
            pairs = [(one.outputs[0], other_.inputs[0]), (other_.outputs[0], one.inputs[0])][: 2 if kind == "two" else 1]
        for feed, to in (*pairs, (one.outputs[0], out.inputs[0])):
            tree.links.new(feed, to)
        return tree

    class Endless(Exception):
        """What stops a reading that is not done in a while."""

    def stop(thread=threading.get_ident()):
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread), ctypes.py_object(Endless))

    unread = []
    for kind in ("two", "itself", "zone"):
        tree, told, late = looped(kind), None, threading.Timer(5.0, stop)
        late.start()
        try:
            told = NodeGroup.said(tree)
        except Endless:
            unread.append(kind)
        finally:
            late.cancel()
        if told is not None and told != NodeGroup.said(tree.copy()):
            unread.append(f"{kind}: a copy is another")
    check("a group whose links go round is read, a copy as it is", not unread, unread)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))

for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(line.startswith('OK') for line in lines) else 'FAIL'}===")
