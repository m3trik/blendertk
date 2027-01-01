# coding=utf-8
"""Each shader Blender has, there and back: any but a Principled BSDF and an Emission arrived in
Maya gray, with no word of it, and what only Blender's shaders and materials hold (a sheen, a
film, a subsurface, backface culling, the color of a solid viewport) was dropped. Each is in
Maya what it draws, returns as itself with its own numbers, from the file alone, and what Maya
cannot draw is said. Added: 2026-12-23

Run: blender -b --factory-startup --python blendertk/tests/test_shader_node_trip.py
"""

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


tmp = tempfile.mkdtemp(prefix="btk_shader_nodes_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.mat_utils.mat_manifest import MatManifest
    from blendertk.node_utils._node_utils import NodeUtils

    bpy.ops.wm.read_factory_settings(use_empty=True)

    def worn(name, shader=None):
        """A triangle wearing a new material *name*, of *shader*; ``(the material, its shader node)``."""
        mesh = bpy.data.meshes.new(f"{name}_mesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(f"{name}_obj", mesh)
        bpy.context.scene.collection.objects.link(obj)
        mat = MatUtils.create_mat(shader or "standard", name=name)
        mesh.materials.append(mat)
        return mat, MatManifest._shader(mat)[0]

    def plain(value):
        return tuple(round(float(part), 5) for part in value) if hasattr(value, "__len__") and not isinstance(value, str) else round(value, 5) if isinstance(value, float) else value

    def state(mat):
        """What *mat* is: its shader's type, each of its numbers and settings, what lays it over
        what is behind it, and the material's own settings."""
        shader, sockets = MatManifest._shader(mat)
        if shader is None:
            return {"type": None}
        never = set(bpy.types.ShaderNode.bl_rna.properties.keys())
        held = {f".{prop.identifier}": getattr(shader, prop.identifier) for prop in shader.bl_rna.properties if prop.identifier not in never and prop.type != "POINTER"}
        numbers = {}
        for socket in shader.inputs:
            if hasattr(socket, "default_value") and not socket.hide_value and socket.name != "Weight":
                value = plain(socket.default_value)
                numbers[socket.name] = value[:3] if socket.type == "RGBA" else value  # a color's alpha is read by nothing
        for name in ("Opacity", "Transparency"):  # one laid under a Transparent BSDF is over it by the rest
            if name in sockets and sockets[name].node != shader:
                numbers["over"] = round(sockets[name].default_value if name == "Opacity" else 1.0 - sockets[name].default_value, 5)
        ids = set(bpy.types.ID.bl_rna.properties.keys())
        own = {prop.identifier: plain(getattr(mat, prop.identifier)) for prop in mat.bl_rna.properties
               if prop.identifier not in ids and prop.type not in ("POINTER", "COLLECTION") and not prop.is_readonly}  # fmt: skip
        return {"type": shader.bl_idname, **held, **numbers, **{f"material {name}": value for name, value in own.items()}, "properties": sorted(NodeUtils.given_properties(mat.keys()))}

    # --- every shader, each number of it other than Blender makes it ----------------------
    kinds = [node_type for node_type, row in MatManifest.NODE_TABLE.items() if row.get("kind") == "shader"]
    check("every shader that is one lobe has a row", len(kinds) >= 14, kinds)
    for node_type in kinds:
        mat, shader = worn("s_" + node_type.replace("ShaderNode", "").replace("Bsdf", "").lower(), node_type)
        for at, socket in enumerate(shader.inputs):
            if socket.hide_value or socket.name == "Weight" or not hasattr(socket, "default_value"):
                continue
            number = 0.3 + 0.01 * at + (1.0 if "IOR" in socket.name else 0.0)
            if socket.name == "Strength":  # an Emission's is in its color in Maya, and stays there
                continue
            if socket.type == "VALUE":
                socket.default_value = number
            elif socket.type == "BOOLEAN":  # Principled's Thin Wall (5.3)
                socket.default_value = True
            else:
                socket.default_value = (number, 0.5, 0.7, 1.0)[: len(socket.default_value)]
    bpy.data.materials["s_principled"].node_tree.nodes["Principled BSDF"].distribution = "GGX"
    MatManifest._shader(bpy.data.materials["s_toon"])[0].component = "GLOSSY"

    # --- the settings of a material, and each other way a surface is put together ---------
    mat, _shader = worn("set")
    mat.use_backface_culling, mat.diffuse_color, mat.roughness, mat.pass_index, mat.surface_render_method = True, (1.0, 0.0, 1.0, 0.5), 0.9, 4, "BLENDED"

    def mixed(name, shader, other, node="ShaderNodeMixShader", factor=0.25):
        mat, one = worn(name, shader)
        tree = mat.node_tree
        both, two = tree.nodes.new(node), tree.nodes.new(other)
        out = one.outputs[0].links[0].to_socket
        first = 1 if node == "ShaderNodeMixShader" else 0
        if first:
            both.inputs[0].default_value = factor
        tree.links.new(one.outputs[0], both.inputs[first])
        tree.links.new(two.outputs[0], both.inputs[first + 1])
        tree.links.new(both.outputs[0], out)
        return mat, one

    mixed("cut", "ShaderNodeBsdfDiffuse", "ShaderNodeBsdfTransparent")
    mixed("cut_lit", None, "ShaderNodeBsdfTransparent")
    mixed("glows", None, "ShaderNodeEmission", "ShaderNodeAddShader")
    mat, shader = worn("told")
    told = mat.node_tree.nodes.new("ShaderNodeRGB")
    told.outputs[0].default_value = (1.0, 0.5, 0.0, 1.0)
    mat.node_tree.links.new(told.outputs[0], shader.inputs["Base Color"])
    mat, _shader = worn("hole", "ShaderNodeHoldout")
    mat.diffuse_color = (0.0, 1.0, 1.0, 1.0)

    before = {mat.name: state(mat) for mat in bpy.data.materials}
    said = {name: MatManifest.reading(bpy.data.materials[name]) for name in before}
    check("a constant color feeds as a value", [round(p, 4) for p in said["told"]["props"]["base_color"]] == [1.0, 0.5, 0.0], said["told"])
    check("a shader over a Transparent BSDF has an opacity", round(said["cut"]["props"]["opacity"], 4) == 0.75 and round(said["cut_lit"]["props"]["opacity"], 4) == 0.75, (said["cut"], said["cut_lit"]))
    check("a shader beside the one read is said", any("Emission" in line for line in said["glows"].get("unread") or ()), said["glows"].get("unread"))
    check("one no reading states is said", any("Holdout" in line for line in said["hole"].get("unread") or ()), said["hole"])
    check("one whose color alone is read says so", any("color alone" in line for line in said["s_toon"].get("unread") or ()), said["s_toon"].get("unread"))
    check("a plain one says nothing", not any(said[name].get("unread") for name in ("s_diffuse", "s_glass", "s_metallic", "s_principled", "set", "cut")),
          {name: said[name].get("unread") for name in before if said[name].get("unread")})  # fmt: skip

    for trip in ("once", "twice"):
        path = os.path.join(tmp, f"{trip}.ma")
        notices = MaStating.save(path).notices
        with open(path, encoding="utf-8") as held:  # the file alone, with no word of a transfer's in it
            kept = [line for line in held if not line.startswith("//@")]
        with open(path, "w", encoding="utf-8", newline="\n") as held:
            held.writelines(kept)
        scene = ptk.MaTextScene(ptk.MaText.load(path))
        materials = ptk.MaMaterials(scene, path)
        shaders = {ptk.MaText.given(node): node for node in scene.scene.nodes.values() if node.type in ptk.MaShading.SHADERS}
        check(f"{trip}: every material is in the file", set(before) <= set(shaders), sorted(set(before) - set(shaders)))
        wrong = {}
        for name, was in said.items():
            now = materials.reading(shaders[name]).get("props") or {}
            for value, number in (was.get("props") or {}).items():
                if value == "base_weight":  # in the color it scales
                    continue
                if value not in now:
                    wrong[name, value] = number, None
                    continue
                pairs = zip(number, now[value]) if isinstance(number, list) and isinstance(now[value], list) else [(ptk.MaterialFamilies.opacity_scalar(number), ptk.MaterialFamilies.opacity_scalar(now[value]))]
                if ptk.RigVerify.worst(abs(a - b) for a, b in pairs) > 1e-4 and not was.get("unlit"):
                    wrong[name, value] = number, now[value]
        check(f"{trip}: Maya's shaders hold what each draws", not wrong, wrong)
        check(f"{trip}: what no Principled BSDF holds, no color, is what a solid view shows",
              [round(p, 4) for p in materials.reading(shaders["hole"])["props"]["base_color"]] == [0.0, 1.0, 1.0], materials.reading(shaders["hole"]).get("props"))  # fmt: skip
        noted = "\n".join(notices)
        check(f"{trip}: what Maya cannot draw is said", "s_principled" in noted and "Subsurface Scale" in noted and "color alone" in noted, noted[:600])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        for name, was in before.items():
            if name in ("glows", "hole", "cut_lit", "told"):  # a surface one shader stands for
                continue
            mat = bpy.data.materials.get(name)
            now = state(mat) if mat is not None else {"type": "missing"}
            off = {key: (was.get(key), now.get(key)) for key in {*was, *now} if was.get(key) != now.get(key)}
            off = {key: pair for key, pair in off.items() if not (all(isinstance(p, (float, tuple)) for p in pair) and ptk.RigVerify.worst(abs(a - b) for a, b in zip(*(p if isinstance(p, tuple) else (p,) for p in pair))) < 1e-4)}
            check(f"{trip}: {name} returns as itself", not off, off)
        lit = bpy.data.materials["cut_lit"].node_tree.nodes["Principled BSDF"]
        check(f"{trip}: an opacity by a mix is the shader's own", abs(lit.inputs["Alpha"].default_value - 0.75) < 1e-4, lit.inputs["Alpha"].default_value)
        orange = MatManifest._shader(bpy.data.materials["told"])[0].inputs["Base Color"].default_value
        check(f"{trip}: a color a node told is the shader's", [round(p, 4) for p in orange[:3]] == [1.0, 0.5, 0.0], tuple(orange))
        marks = [mat.name for mat in bpy.data.materials if NodeUtils.MAYA_NODE_TYPE_PROP in mat.keys()]
        check(f"{trip}: no material is marked as one of Maya's", not marks, marks)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

failed = [line for line in lines if line.startswith("FAIL")]
print("\n".join(lines))
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
sys.stdout.flush()
os._exit(1 if failed else 0)
