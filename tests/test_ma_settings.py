"""blendertk settings test (``_settings.py``, ``ptk.MaEval.settings``): what only one app sets of
a node, of a bone or of what a node draws rides it by name, and is set again where it came from.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_settings.py

Added: 2026-12-21.
"""

import os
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
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.ma_file._settings import Settings  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_settings_")


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path)
    return path


def land(path):
    fresh()
    MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)


def add(name, data=None):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def told(held, *paths):
    return {path: (value if isinstance(value, (bool, int, str)) else round(value, 5) if isinstance(value, float) else [round(v, 5) for v in value]) for path in paths for value in (held.path_resolve(path),)}


try:
    # ---- Blender's own ----------------------------------------------------------------------------
    fresh()
    # What is made to read Blender's own numbers goes again, also when the reading fails.
    held, plain_read = len(bpy.data.objects), Settings._plain
    Settings._known.clear()
    Settings._plain = classmethod(lambda cls, value: 1 / 0)
    try:
        Settings.names("Object")
        check("a reading that fails says so", False)
    except ZeroDivisionError:
        check("a failed reading leaves nothing in the scene", len(bpy.data.objects) == held, len(bpy.data.objects) - held)
    finally:
        Settings._plain = staticmethod(plain_read)
    for kind in Settings.STATED:
        types = {"Object": ("transform",), "Armature": ("transform",), "Mesh": ("mesh",), "Curve": ("nurbsCurve", "bezierCurve"), "Curves": ("nurbsCurve",), "Camera": ("camera",), "Collection": ("objectSet",), "BoneCollection": ("objectSet",), "NlaStrip": ()}.get(kind, ("transform", "joint"))
        both = {name for name in Settings.names(kind) for held in types if name in ptk.MaNodeTypes.get().rows(held)}
        check(f"no setting of a {kind} is named as one of Maya's own", not both, both)
    plain = [add("plain"), add("mesh", bpy.data.meshes.new("mesh")), add("eye", bpy.data.cameras.new("eye"))]
    said = [list(Settings.said(h)) for o in plain for h in (o, o.data) if h]
    # a camera's fit is told always: Maya fills the frame another way than Blender's own fit
    check("a thing as Blender makes it says nothing", [row for rows in said for row in rows] == [("sensorFit", "AUTO")], said)

    fresh()
    cube = bpy.data.meshes.new("box")
    cube.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], [], [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
    edge = cube.attributes.new("crease_edge", "FLOAT", "EDGE").data
    edge[2].value, edge[7].value = 1.0, 0.5
    cube.attributes.new("crease_vert", "FLOAT", "POINT").data[6].value = 0.25
    box = add("box", cube)
    box.show_in_front, box.display_type, box.color, box.pass_index, box.visible_shadow = True, "WIRE", (0.1, 0.2, 0.3, 0.5), 7, False
    box["grid"], box["counts"] = [0.5, 1.5], [1, 2, 3, 4]
    line = bpy.data.curves.new("line", "CURVE")
    line.dimensions, line.resolution_u, line.twist_mode = "3D", 5, "TANGENT"
    spline = line.splines.new("BEZIER")
    spline.bezier_points.add(1)
    spline.bezier_points[1].co = (2, 0, 0)
    add("line", line)
    eye = add("eye", bpy.data.cameras.new("eye"))
    eye.data.display_size, eye.data.show_limits, eye.data.dof.aperture_blades = 0.4, True, 6
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, at in (("hip", 0), ("knee", 1)):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, at), (0, 0, at + 1)
    arm.data.edit_bones["knee"].parent = arm.data.edit_bones["hip"]
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.data.display_type, arm.show_in_front = "STICK", True
    hip, knee = arm.pose.bones
    hip.bone.bbone_segments, hip.bone.bbone_curveinx, hip.bbone_curveinx = 8, 0.2, 0.1
    knee.use_ik_limit_x, knee.ik_min_x, knee.ik_stiffness_y, knee.bone.envelope_distance = True, -0.5, 0.3, 0.7
    knee.color.palette = "THEME04"
    props = bpy.data.collections.new("props")
    bpy.context.scene.collection.children.link(props)
    bpy.context.scene.collection.objects.unlink(box)
    props.objects.link(box)
    props.color_tag, props.hide_select, props["batch"] = "COLOR_03", True, 7
    legs = arm.data.collections.new("legs")
    legs.assign(hip.bone)
    legs.is_visible, legs["side"] = False, "left"

    def seen():
        objects = bpy.data.objects
        bones = next(o for o in objects if o.type == "ARMATURE")
        mesh = objects["box"].data
        ends = {tuple(sorted(tuple(round(v, 3) for v in mesh.vertices[i].co) for i in e.vertices)): round(c.value, 5) for e, c in zip(mesh.edges, mesh.attributes["crease_edge"].data) if c.value}
        points = {tuple(round(v, 3) for v in p.co): round(c.value, 5) for p, c in zip(mesh.vertices, mesh.attributes["crease_vert"].data) if c.value}
        return {
            "box": told(objects["box"], "show_in_front", "display_type", "color", "pass_index", "visible_shadow"),
            "own": {name: value.to_list() for name, value in objects["box"].items()},
            "creases": (ends, points),
            "line": told(objects["line"].data, "resolution_u", "twist_mode", "dimensions"),
            "eye": told(objects["eye"].data, "display_size", "show_limits", "dof.aperture_blades"),
            "arm": {**told(bones, "show_in_front"), **told(bones.data, "display_type")},
            "hip": {**told(bones.pose.bones["hip"], "bbone_curveinx"), **told(bones.data.bones["hip"], "bbone_segments", "bbone_curveinx")},
            "knee": {**told(bones.pose.bones["knee"], "use_ik_limit_x", "ik_min_x", "ik_stiffness_y", "color.palette"), **told(bones.data.bones["knee"], "envelope_distance")},
            "keys": {o.name: sorted(o.keys()) for o in objects},
            "props": {**told(bpy.data.collections["props"], "color_tag", "hide_select"), **bpy.data.collections["props"]},
            "legs": {**told(bones.data.collections_all["legs"], "is_visible"), **bones.data.collections_all["legs"]},
        }

    was = seen()
    for lap in (1, 2):
        path = write(f"blender{lap}")
        land(path)
        now = seen()
        for part in was:
            check(f"lap {lap}: {part}: what Blender alone sets is as it was", now[part] == was[part], (was[part], now[part]))
    given = ptk.MaText.load(path).find("box")[0].added
    check("each is an attribute of its node, by Blender's name for it", {"showInFront", "displayType", "passIndex"} <= set(given), sorted(given))

    # ---- Maya's own ---------------------------------------------------------------------------------
    source = os.path.join(tmp, "maya.ma")
    with open(source, "w", encoding="utf-8") as held:
        held.write("""//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "ctl";
	setAttr ".ove" yes;
	setAttr ".ovc" 13;
	setAttr ".uocol" yes;
	setAttr ".oclr" -type "float3" 1 0.5 0 ;
	setAttr ".mntl" -type "double3" -5 -1 -1 ;
	setAttr ".mtxe" yes;
	setAttr ".mnrl" -type "double3" -45 -45 -45 ;
createNode nurbsCurve -n "ctlShape" -p "ctl";
	setAttr -k off ".v";
	setAttr ".ls" 3;
	setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 1 0 0 ;
createNode transform -n "box";
createNode mesh -n "boxShape" -p "box";
	setAttr ".ove" yes;
	setAttr ".ovdt" 2;
	addAttr -ci true -sn "aiSubdivType" -ln "aiSubdivType" -at "enum" -en "none:catclark:linear" ;
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".dsm" 2;
	setAttr ".ai_subdiv_type" 1;
	setAttr -s 4 ".vt[0:3]"  0 0 0 1 0 0 1 1 0 0 1 0;
	setAttr -s 4 ".ed[0:3]"  0 1 0 1 2 0 2 3 0 3 0 0;
	setAttr -ch 4 ".fc[0]" -type "polyFaces" f 4 0 1 2 3 ;
	setAttr ".cd" -type "dataPolyComponent" Index_Data Edge 1 2 3 ;
createNode joint -n "hip";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".sd" 1;
	setAttr ".typ" 2;
createNode transform -n "eye";
createNode camera -n "eyeShape" -p "eye";
	setAttr -k off ".v";
	setAttr ".coi" 44;
	setAttr ".imn" -type "string" "eye";
	setAttr ".dr" yes;
createNode transform -n "hide";
createNode mesh -n "hideShape" -p "hide";
	setAttr -k off ".v";
createNode mesh -n "hideShapeOrig" -p "hide";
	setAttr -k off ".v";
	setAttr ".io" yes;
	setAttr -s 3 ".vt[0:2]"  0 0 0 1 0 0 1 1 0;
	setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
	setAttr -ch 3 ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode transform -n "wire";
createNode nurbsCurve -n "wireShape" -p "wire";
	setAttr -k off ".v";
createNode nurbsCurve -n "wireShapeOrig" -p "wire";
	setAttr -k off ".v";
	setAttr ".io" yes;
	setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 0 1 0;
createNode skinCluster -n "hideSkin";
	setAttr -s 3 ".wl[0:2].w" 1 0 1 1 0 1 1 0 1;
	setAttr ".bm" 1;
	setAttr ".ucm" yes;
	setAttr ".mi" 5;
	setAttr ".mmi" yes;
	setAttr ".nw" 2;
createNode skinCluster -n "wireSkin";
	setAttr -s 2 ".wl[0:1].w" 1 0 1 1 0 1;
	setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
	setAttr ".mi" 4;
connectAttr "hip.wm" "hideSkin.ma[0]";
connectAttr "hideShapeOrig.w" "hideSkin.ip[0].ig";
connectAttr "hideShapeOrig.o" "hideSkin.orggeom[0]";
connectAttr "hideSkin.og[0]" "hideShape.i";
connectAttr "hip.wm" "wireSkin.ma[0]";
connectAttr "wireShapeOrig.ws" "wireSkin.ip[0].ig";
connectAttr "wireShapeOrig.l" "wireSkin.orggeom[0]";
connectAttr "wireSkin.og[0]" "wireShape.cr";
createNode transform -n "bare";
createNode mesh -n "bareShape" -p "bare";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".dcc" -type "string" "Ambient+Diffuse";
	setAttr -s 3 ".vt[0:2]"  0 0 0 1 0 0 1 1 0;
	setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
	setAttr -ch 3 ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
""".replace('addAttr -ci true -sn "aiSubdivType" -ln "aiSubdivType" -at "enum" -en "none:catclark:linear" ;', "").replace("\n\t\n", "\n"))

    def creased(text, node):
        """Each creased edge's ends, by the points of the mesh, and its level."""
        mesh = ptk.MaMesh.of(ptk.MaEval(text), node) if node.type == "mesh" else None
        return {tuple(sorted(mesh.points[i] for i in mesh.edges[edge][:2])): round(level, 4) for edge, level in mesh.edge_creases.items()} if mesh else None

    def set_on(path):
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        nodes = {n.name: n for n in text.nodes.values() if n.name in ("ctl", "ctlShape", "boxShape", "hip", "eyeShape", "bareShape")}
        skins = {n.name: ptk.MaSkin.settings(values, n) for n in text.nodes.values() if n.type == "skinCluster"}
        return {**skins, **{name: {a: (tuple(round(v, 4) for v in got) if isinstance(got, tuple) else got) for a in sorted({*values.settings(n), *(a for a in n.added if a[:2] == "ai")}) for got in (values.get(n, a),)} for name, n in nodes.items()}}, {
            name: (creased(text, n), sorted(a for a in n.added if a[:2] != "ai" and a != "lockInfluenceWeights")) for name, n in nodes.items()
        }

    had, others = set_on(source)
    creases = others["boxShape"][0]
    check("a crease is read", creases == {((0.0, 1.0, 0.0), (1.0, 1.0, 0.0)): 3.0}, creases)
    check("what is set of a node only Maya has is told, and nothing else", {name: sorted(row) for name, row in had.items()} == {
        "ctl": ["minTransLimit", "minTransXLimitEnable", "outlinerColor", "overrideColor", "overrideEnabled", "useOutlinerColor"],
        "ctlShape": ["lineWidth"], "boxShape": ["aiSubdivType", "displaySmoothMesh", "overrideDisplayType", "overrideEnabled"], "hip": ["side", "type"], "eyeShape": ["centerOfInterest", "displayResolution"], "bareShape": [],
        "hideSkin": ["maintainMaxInfluences", "maxInfluences", "normalizeWeights"], "wireSkin": ["bindMethod", "maxInfluences", "useComponentsMatrix"],
    }, {name: sorted(row) for name, row in had.items()})
    path = source
    for lap in (1, 2):
        land(path)
        if lap == 1:
            here = bpy.data.objects["ctl"]
            box = bpy.data.objects["box"]
            check("it rides Blender's own by its name", (here.get("overrideColor"), box.data.get("aiSubdivType") is not None, here.data.get("lineWidth")) == (13, True, 3.0), (dict(here.items()), dict(box.data.items()), dict(here.data.items())))
            check("but what Blender has: a mesh shown smooth wears a Subdivision", "SUBSURF" in [m.type for m in box.modifiers] and "displaySmoothMesh" not in box.data.keys(), dict(box.data.items()))
            check("a crease is Blender's", max(c.value for c in bpy.data.objects["box"].data.attributes["crease_edge"].data) > 0.5)
        path = write(f"maya{lap}")
        now, beside = set_on(path)
        for name in had:
            check(f"lap {lap}: {name}: what Maya alone sets is as it was", now.get(name) == had[name], (had[name], now.get(name)))
        check(f"lap {lap}: and no node is given another", not any(added for _crease, added in beside.values()), beside)
        check(f"lap {lap}: a crease is as it was", beside["boxShape"][0] == creases, beside["boxShape"][0])

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
