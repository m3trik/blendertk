# coding=utf-8
"""Blender's builder asks for all each op of a rig graph says (``ptk.RigGraph.OPS``), or its
exceptions name it: a parameter Maya's reader says and this builder forgets would be lost with
nothing said. Watched while it builds (``ptk.RigOpWatch``), as Maya's is in
``pythontk/tests/test_rig_ops.py``.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_ops.py
"""

import gzip
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_rig_ops_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    #: Files Maya wrote whose records are, between them, most of what each op may say.
    FILES = ("ma_lost_up", "ma_stretches", "ma_anim_layers", "ma_rivets_left", "ma_shares")
    #: The way, as its file states it.
    SHAPE = {"form": "open", "degree": 3, "knots": [0, 0, 0, 1, 1, 1], "cvs": [[0, 0, 0], [0, 1.5, 0], [0, 3, 0], [0, 4, 0]]}
    #: What the builder never asks for, and why that loses nothing.
    LEFT = {
        "transform/ik": {
            "solver": "whether a pole holds its plane is told by the pole there is",
            "pole_ref.role": "its source is found by its own role",
            "blend_by": "asked by RigRecord.free_ids",
        },
        "transform/spline_ik": {"blend_by": "asked by RigRecord.free_ids"},
        "transform/stack": {"program": "Blender has the constraints it is of"},
    }

    def stage():
        """A goal, what looks at it, a way, a sheet with a map and a chain along the way."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene, made = bpy.context.scene, {}
        for name, at in (("goal", (0, 0, 1)), ("eye", (0, 0, 0)), ("up", (0, 1, 0))):
            made[name] = bpy.data.objects.new(name, None)
            made[name].location = at
        data = bpy.data.curves.new("way", "CURVE")
        data.dimensions = "3D"
        line = data.splines.new("NURBS")
        line.points.add(3)
        line.use_endpoint_u = True
        for point, at in zip(line.points, ((0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0))):
            point.co = (*at, 1.0)
        sheet = bpy.data.meshes.new("sheet")
        sheet.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        for loop, at in zip(sheet.uv_layers.new(name="map1").data, ((0, 0), (1, 0), (1, 1), (0, 1))):
            loop.uv = at
        made["way"], made["sheet"] = bpy.data.objects.new("way", data), bpy.data.objects.new("sheet", sheet)
        for obj in made.values():
            scene.collection.objects.link(obj)
        made["skel"] = RigUtils.create_armature("skel")
        bones = RigUtils.add_bone_chain(made["skel"], [(0.0, float(y), 0.0) for y in range(5)], prefix="b")
        bpy.context.view_layer.update()
        return list(made.values()), ["/skel/" + "/".join(bones[: at + 1]) for at in range(4)]

    def more(chain):
        """Records that say what none of :data:`FILES` does."""
        eye, joints = {"id": "/eye", "channels": ["rotate"]}, {"chain": chain, "channels": ["rotate"]}
        goal, up, way, sheet = {"id": "/goal"}, {"id": "/up"}, {"role": "curve", "id": "/way"}, {"role": "surface", "id": "/sheet"}
        spline = {"aim_axis": [0, 1, 0], "up_axis": [0, 0, 1]}
        ends = {"kind": "object_axis", "role": "up_start", "axis": [0, 0, 1], "end": {"role": "up_end", "axis": [0, 0, 1]}}
        still = {"kind": "axis", "vector": [0, 0, 1], "end": {"vector": [1, 0, 0]}}
        ramp = {"distribution": "ramp", "turns": [0, 0.5, 1], "scale": 0.5, "roll": 0.0, "start": 0.0, "end": 0.0}
        up_ref = {"kind": "object_axis", "role": "up", "axis": [0, 0, 1]}
        leash, bent = {"type": "LIMIT_DISTANCE", "settings": {"distance": 1.5}, "target": "a", "influence": "I0"}, {"type": "IK", "settings": {"chain_count": 3}, "target": "goal", "pole": "pole"}
        whole = {"compose": "matrix", "blend": 0.5, "blend_whole": {"translate": ["x"], "rotate": ["x", "y", "z"]}}
        steps = "x: float = I[0]\nk: int = 0\nwhile k < 2:\n    x = x * 0.5 + lookup(0, x)\n    k = k + 1\nO[0] = x"
        yield "channel/program", "/steps.O", [{"role": "I0", "plug": "/goal.translate.x"}], {"program": steps, "tables": [{"axes": [[0.0, 2.0]], "values": [1.0, 5.0]}]}
        yield "transform/blend", {"id": "/eye", "channels": ["translate", "rotate"]}, [{"role": "space", **goal}], whole
        lets_go = {"role": "space", **goal, "weight": {"plug": "/up.translate.x"}}
        yield "transform/blend", {"id": "/eye", "channels": ["scale"]}, [lets_go], {"maintain_offset": False, "blend": 1.0, "blend_adds": {}, "rest": {"scale": [1, 1, 1]}}
        yield "transform/aim", eye, [{"role": "target", **goal}, {"role": "up", **up}], {"aim_axis": [1, 0, 0], "up_axis": [0, 1, 0], "up_ref": up_ref}
        yield "transform/aim", eye, [{"role": "target", **goal}], {"aim_axis": [1, 0, 0], "skip": {"rotate": ["x"]}}
        still_there, halves = {"translate": [0, 0, 0], "rotate": [0, 0, 0]}, {"half_turns": {"x": 1, "y": -1, "z": 1}}
        yield "transform/aim", eye, [{**lets_go, "role": "target"}, {"role": "up", **up}], {"aim_axis": [1, 0, 0], "up_axis": [0, 1, 0], "up_ref": up_ref, "blend": 1.0, "blend_adds": still_there, "rest": still_there}
        yield "transform/spline_ik", joints, [way, {"role": "up_start", **up}, {"role": "up_end", **goal}], {**spline, "up_ref": ends, "twist": {"distribution": "start_end", "start": 0.1, "end": 0.3}}
        yield "transform/spline_ik", joints, [way], {**spline, "up_ref": still, "twist": ramp}
        yield "transform/spline_ik", joints, [way], {"blend": 0.5, "stretch": {"enabled": True, "mode": "arc_length", "side": -0.5}}
        yield "transform/path", {"id": "/eye", "channels": ["translate", "rotate"]}, [way, {"role": "up", **up}], {"u": 0.5, "bank": {"scale": 1.0, "limit": 1.0}, "twist": {"up": 0.2}, "up_ref": up_ref}
        yield "transform/path", {"id": "/eye", "channels": ["translate", "rotate"]}, [way], {"u": 0.5, "up_ref": {"kind": "axis", "vector": [0, 0, 1]}}
        spot, spans = {"id": "/eye", "channels": ["translate"]}, {"parametric": [0.0, 1.0], "follow": False}
        yield "transform/path", spot, [way], {"kind": "point", "u": 0.5, "percent": True, "local": True, **spans}
        yield "transform/path", spot, [way, {"role": "near", **goal}], {"kind": "nearest", **spans}
        yield "transform/rivet", {"id": "/eye", "channels": ["translate", "rotate"]}, [{**sheet, "u": 0.5, "v": 0.5}], {"kind": "follicle", "offset": {"translate": [0, 0, 1]}}
        yield "transform/rivet", {"id": "/eye", "channels": ["translate", "rotate"]}, [{**sheet, "u": 0.5, "v": 0.5, "weight": {"plug": "/up.translate.x"}}, sheet], {"kind": "constraint", "rest": still_there}
        apart = {"blend_interp": "euler", "blend_axes": {"translate": dict(zip("xyz", (0.1, 0.2, 0.3))), "rotate": dict(zip("xyz", (0.1, 0.2, 0.3)))}}
        yield "transform/blend", {"id": "/eye", "channels": ["translate", "rotate"]}, [{"role": "space", **goal}], {"compose": "matrix", "blend": 0.5, **apart}
        yield "transform/blend", eye, [{"role": "space", **goal}, {"role": "space", **up}], {"maintain_offset": False, "blend": 0.5, "blend_interp": "euler", **halves}
        for mixed in ({"blend_whole": {"rotate": ["x"]}, **halves}, {"blend_axes": {"rotate": {"x": 0.2}}}):
            yield "transform/aim", eye, [{"role": "target", **goal}], {"aim_axis": [1, 0, 0], "up_axis": [0, 1, 0], "up_ref": {"kind": "axis", "vector": [0, 0, 1]}, "blend": 0.5, "blend_interp": "euler", **mixed}
        for mixed in ({"blend_interp": "euler", **halves}, {"blend_whole": {"translate": ["x"], "rotate": ["x", "y", "z"]}}, {"blend_interp": "euler", "blend_adds": still_there}, apart):
            yield "transform/path", {"id": "/eye", "channels": ["translate", "rotate"]}, [way], {"u": 0.5, "up_ref": {"kind": "axis", "vector": [0, 0, 1]}, "blend": 0.5, **mixed}
            yield "transform/rivet", {"id": "/eye", "channels": ["translate", "rotate"]}, [{**sheet, "u": 0.5, "v": 0.5}], {"kind": "follicle", "blend": 0.5, **mixed}
        beside = {"skip": {"translate": ["x"], "rotate": ["z"]}}
        yield "transform/path", {"id": "/eye", "channels": ["translate", "rotate"]}, [way], {"u": 0.5, "up_ref": {"kind": "axis", "vector": [0, 0, 1]}, **beside}
        yield "transform/rivet", {"id": "/eye", "channels": ["translate", "rotate"]}, [{**sheet, "u": 0.5, "v": 0.5}], {"kind": "follicle", **beside}
        past = {"blend": 0.5, "blend_interp": "euler", "rest": {**still_there, "angles": [0, 0, 6.5]}}  # rests past half a turn
        yield "transform/blend", eye, [lets_go], {"maintain_offset": False, **past}
        yield "transform/aim", eye, [{**lets_go, "role": "target"}, {"role": "up", **up}], {"aim_axis": [1, 0, 0], "up_axis": [0, 1, 0], "up_ref": up_ref, **past}
        yield "transform/rivet", {"id": "/eye", "channels": ["translate", "rotate"]}, [{**sheet, "u": 0.5, "v": 0.5, "weight": {"plug": "/up.translate.x"}}], {"kind": "constraint", **past, **halves}
        yield "transform/surface", {"id": "/eye", "channels": ["translate"]}, [sheet], {"walks": True}
        yield "transform/surface", {"id": "/eye", "channels": ["translate"]}, [way], {}
        yield "transform/ik", {"chain": chain[:3], "channels": ["rotate"]}, [{"role": "goal", **goal}, {"role": "pole", **up}], {"bend": {"sizes": []}, "pole_angle": 0.2, "constraints": [bent]}
        turned = {"type": "IK", "settings": {"chain_count": 3, "use_rotation": True}, "target": "goal"}
        yield "transform/ik", {"chain": chain[:3], "channels": ["rotate"]}, [{"role": "goal", **goal}], {"blend": 1.0, "turns_end": True, "tip": [0, 1, 0], "constraints": [turned]}
        yield "transform/stack", {"id": "/eye", "channels": ["offset_parent"]}, [{"role": "a", **goal}, {"role": "I0", "weight": 1.0}], {"constraints": [leash]}
        yield "idle/stack", {"id": "/eye"}, [{"role": "a", **goal}, {"role": "I0", "weight": 0.0}], {"constraints": [leash]}
        yield "transform/character", {"chain": chain[:1], "parts": ["Hips"], "channels": ["rotate"]}, [], {"name": "who", "definition": {"at": 1}, "settings": {}}
        yield "points/skin", {"id": "/way"}, [{"role": "influence", "id": chain[0]}], {
            "geometry": "curve", "weights": [[1.0]] * 4, "bind": [[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]], "rest_points": [[0, 0, 0], [0, 1.5, 0], [0, 3, 0], [0, 4, 0]],
        }  # fmt: skip

    def lands(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        return MayaSceneImport().import_scene(path)

    capability = ptk.RigCapability.from_dict(RigGraphBuilder.capability())
    said = {}
    with ptk.RigOpWatch(capability) as watch:
        for name in FILES:
            path = os.path.join(tmp, f"{name}.ma")
            with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", f"{name}.ma.gz"), "rb") as packed, open(path, "wb") as plain:
                shutil.copyfileobj(packed, plain)
            lands(path)
        for at in range(len(list(more(["/b"] * 4)))):
            objects, chain = stage()
            key, target, sources, params = list(more(chain))[at]
            shape, op = key.split("/")
            names = ["/goal", "/eye", "/up", "/way", "/sheet", "/skel", *chain]
            graph = {
                "version": 1,
                "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "angular_unit": "rad", "fps": 24},
                "nodes": [*({"id": i, "shape": SHAPE} if i == "/way" else {"id": i} for i in names), {"id": "/steps", "kind": "program"}],
                "records": [{"id": "r1", "shape": shape, "op": op, "target": target, "sources": sources, "params": params}],
            }
            report = RigGraphBuilder().build(graph, objects)["report"]
            said[f"{at}:{key}"] = [(entry["reason"], str(entry.get("detail"))[:200]) for entry in report if entry["kind"] != "native"]
    unasked = watch.unasked(LEFT)
    check("the builder asks for all each op it builds says, or names it", unasked == [], unasked)
    check("and every record made for it is built", not any(said.values()), {key: told for key, told in said.items() if told})
except Exception:
    traceback.print_exc()
    check("suite ran to completion", False, traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
print(f"===RESULT: {'PASS' if lines and all(line.startswith('OK') for line in lines) else 'FAIL'}=== ({sum(line.startswith('OK') for line in lines)}/{len(lines)})")
