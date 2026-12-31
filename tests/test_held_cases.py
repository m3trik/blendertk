"""Each row of the page that maps the one app to the other, and each kind of node the reader works by, has a case.

The page's tables (``pythontk/docs/reference/formats/scene_conversion.md``) are the contract; the cases are Maya's
(``pythontk/tests/fixtures``) and the scenes of ``test_blender_scene_trip.py``. A row, or a kind of node, that
is new turns this red until a case holds it and :data:`ROWS` says by what it is known there, or another suite does
and it is said which. It opens no scene: any Python runs it, Blender's own too.
"""

import ast
import re
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "blendertk", ROOT / "pythontk", ROOT / "pythontk" / "tests"):
    sys.path.insert(0, str(path))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


def made(*kinds):
    """What a Maya case with a node of each of *kinds* says."""
    return tuple(rf"^createNode {kind}\b" for kind in kinds)


def wired(*ends):
    """And one with a wire from the first of *ends* into the second, each an attribute's short name."""
    return rf'^connectAttr "[^"]*\.{ends[0]}" "[^"]*\.{ends[1]}"'


BLENDER, KEYS = "test_blender_scene_trip.py", r"animCurve(T[LAU]|U[LAU])"
CURVES = ("nurbsCurve", "bezierCurve")

#: ``{the first words of a row, as many as tell it: what one case that holds it says}``: patterns that all are in the
#: text of one Maya case; after a file's name, in it (of the Blender trip, in one scene's source).
ROWS = {
    # Objects and places
    "that attribute, where what plays it goes past": "test_maya_scene_trip.py: ma_past_ends",
    "transform": made("transform", KEYS),
    "group": made("transform"),
    "locator": made("locator"),
    "a transform that draws several things": "test_many_shapes_trip.py: mesh",
    "several curves under one transform": "test_many_shapes_trip.py: nurbsCurve",
    "joint": made("joint"),
    "node over a skeleton": (*made("transform"), r'^createNode joint -n "[^"]+" -p "[^"]+"'),
    "joint with curves of its own": 'createNode nurbsCurve -n "[^"]+" -p "[^"]*(joint|bone|ctl|knee|hip)[^"]*"',
    "a joint's *Draw Style* None": r'setAttr[^\n]* "\.ds" 2;',
    "rotate order": r'setAttr[^\n]* "\.ro" [1-5];',
    "rotate curves in a quaternion interpolation": r'setAttr "\.roti" [2-6];',
    "rotate curves, in quaternion interpolation": r'setAttr "\.roti" [2-6];',
    "rotate pivot and scale pivot, one point": r'setAttr[^\n]* "\.rp" -type',
    "a rotate pivot the origin cannot be": wired(r"o", r"rpx?"),
    "rotate axis of an object whose turn": (r'setAttr[^\n]* "\.ra" -type', KEYS),
    "rotate axis at a root": r'setAttr[^\n]* "\.ra" -type',
    "joint orient": r'setAttr[^\n]* "\.jo" -type',
    "a joint that sets its parent joint's own size aside": (wired("s", "is"), KEYS),
    "translate of a joint that stands turned": made("joint", "animCurveTL"),
    "turn of a joint bound turned": (*made("joint", "skinCluster"), r'"\.jo" -type'),
    "rotate axis of a joint": (*made("joint"), r'setAttr[^\n]* "\.ra" -type'),
    "shear": r'setAttr[^\n]* "\.sh" -type',
    "inherits transform, off": r'setAttr[^\n]* "\.it" no;',
    "a file reference": r"^file -r ",
    "instance": r"^parent -s -nc -r -add ",
    "an instance whose places wear other materials": "test_ma_materials.py: instObjGroups|instance",
    "a group and what it holds": "test_placed_trip.py: instance_collection",
    "display layer": made("displayLayer"),
    "set": made("objectSet"),
    "visibility": r'setAttr[^\n]* "\.v" no;',
    "a compound whose parts are its own name": r"pair",
    "an attribute a person added": r"^\taddAttr ",
    "limits of translate, rotate and scale": r'"\.m[trs][xyz]e" yes',
    "a size of 0": r'setAttr[^\n]* "\.s" -type "double3" 0 ',
    "`<name>_description`": "_description",
    "`<name>_choices`": "test_ma_file.py: _choices",
    "an attribute of several switches": f"{BLENDER}: switches",
    "limits of a joint an IK turns": (*made("ikHandle", "joint"), r'"\.mr[xyz]e" yes'),
    "an axis a joint keeps from its IK": r'setAttr[^\n]* "\.jt[xyz]" no;',
    "the color a control is drawn in": r'setAttr[^\n]* "\.ovc" ',
    "a *Drawing Override* by RGB": r'setAttr[^\n]* "\.ovrgb" -type',
    "the other settings of a *Drawing Override*": r'setAttr[^\n]* "\.ovdt" ',
    # Meshes and what bends them
    "mesh": made("mesh"),
    "a primitive whose history is live": made("polyCube"),
    "a modeling history that keeps": "test_ma_mesh_steps.py: polyMoveVertex",
    "a number of such a history that is keyed": "test_ma_played_steps.py: polyMoveVertex",
    "edges no face has": "test_ma_widgets.py: edges",
    "*Quad Split*": r'"\.qsp" ',
    "skin cluster": made("skinCluster"),
    "a skin cluster, or a lattice's deformer, that a parenting stands for": f"{BLENDER}: parent_type",
    "joints along a bone, worked out live": f"{BLENDER}: bbone_segments",
    "cluster": made("cluster"),
    "a skinned mesh its transforms move too": made("skinCluster"),
    "a skinned mesh in no group": made("skinCluster"),
    "a skin whose *Geom Matrix* is wired": "test_ma_shapes.py: \"gm\"",
    "a skin's *Relative Space*": r'"\.rsmd" [12];',
    "blend shape": made("blendShape"),
    "blend shape after a skin": made("blendShape", "skinCluster"),
    "blend shape target that is another mesh": (*made("blendShape"), wired(r"(w|o|ws)[^\"]*", r"it\[0\][^\"]*")),
    "vertices moved on top of a deformer": made("tweak"),
    "`deltaMush`": made("deltaMush"),
    "`softMod`": made("softMod"),
    "`wire`": made("wire"),
    "a deformer's *Envelope*": wired(r"o[^\"]*", "en"),
    "a deformer's *Node State*": r'"\.nds" ',
    "smooth mesh preview": r'"\.dsm" 2;',
    "lattice": made("ffd"),
    "a cluster, a blend shape, or keys, on a lattice's own points": made("ffd", "cluster"),
    "bend, twist, flare": made("deformBend"),
    # Curves, surfaces and hair
    "NURBS curve": made("nurbsCurve"),
    "control points of a curve": (wired(r"o[^\"]*", r"cp\[\d+\][^\"]*"),),
    "NURBS surface that something bends": made("nurbsSurface"),
    "any other NURBS surface": made("nurbsSurface"),
    "Bezier curve": made("bezierCurve"),
    "keys on the `controlPoints` of a Bezier curve": f"{BLENDER}: BEZIER",
    "curve with Arnold's *Render Curve*": "test_ma_curves.py: strand",
    # Cameras, lights and materials
    "camera": made(r'camera -n "(?!persp|top|front|side)'),
    "a camera's *Focus Distance*": "test_focus_trip.py: focus",
    "Render Settings": "test_ma_settings.py: resolution",
    "lights, or cameras, that say the same": f"{BLENDER}: lights",
    "point, spot, directional, area light": made("spotLight"),
    "Arnold area light": "test_ma_file.py: aiAreaLight",
    "Arnold sky dome": "test_ma_skies.py: aiSkyDomeLight",
    "Lambert, Blinn, Phong": made("lambert|blinn"),
    "what wears a shader": made("shadingEngine"),
    "Surface Shader": "test_shader_kind_trip.py: surfaceShader",
    "a Standard Surface, by what it is": "test_shader_kind_trip.py: by its type|kind",
    "a Standard Surface of its color": "test_shader_kind_trip.py: kind",
    "a shader's color": "test_shader_kind_trip.py: diffuse_color",
    "`bsdf<Input>`": "test_shader_kind_trip.py: materialDiffuseColor",
    "what a shader holds that no Principled": "test_shader_kind_trip.py: rollOff|specularRollOff",
    "`place2dTexture`": "test_settings_trip.py: ShaderNodeMapping",
    "`file`: *Filter Type* Off": "test_settings_trip.py: Closest",
    "`bump2d`": "test_settings_trip.py: ShaderNodeBump",
    "`file` with *Use Image Sequence*": "test_sequence_trip.py: SEQUENCE",
    "the scene's shots": "test_scene_kept.py: shot",
    "an expression `<placement>_offset_EXP`": "test_ma_materials.py: _offset_EXP",
    "*Color Gain* and *Color Offset*": "test_ma_materials.py: colorGain",
    "*Invert* of a file": "test_ma_materials.py: invert",
    "*Color Management*": "test_ma_colors.py: color_management",
    # Rigs and animation
    "key curve": made(KEYS),
    "a breakdown key": "test_key_curve.py: breakdown=True",
    "a breakdown key with a special tick": "test_turn_trip.py: GENERATED",
    "a `mute` node on a channel": made("mute"),
    "Time Slider bookmark": "test_marker_trip.py: timeSliderBookmark",
    "driven key": made("animCurveU[LAU]"),
    "*Pre* / *Post Infinity*": (r'"\.pre" 1;', KEYS),
    "*Stepped Next* tangent": r'"\.kot\[[^"]*"[^;]* 17',
    "an on/off or a choice keyed on a slope": r'^createNode animCurve\w+ -n "[^"]*(on|kind|few)[^"]*"',
    "several driven keys on one channel": made("blendWeighted", "animCurveU[LAU]"),
    "a key curve another curve gives its time": wired("o", "i"),
    "a `remapValue` with a bent ramp": made("remapValue"),
    "clusters on a curve": made("cluster", "nurbsCurve"),
    "a skin cluster on a curve": made("skinCluster", "nurbsCurve"),
    "clusters on a curve that was grouped": made("cluster", "nurbsCurve"),
    "the scene's Time Warp": wired("o", "ewt|tw|[^\"]*unwarped[^\"]*|eti") + r"|timewarp",
    "a still *Offset Parent Matrix*": r'"\.opm" -type "matrix"',
    "math, or an expression": made("multiplyDivide"),
    "point, orient, scale, parent, aim constraint": made("pointConstraint|orientConstraint|scaleConstraint|parentConstraint|aimConstraint"),
    "a turn shared by several targets": (*made("orientConstraint"), r'"\.int" [1-4]|"\.w0" '),
    "a constraint that turns a node, where": made("orientConstraint|parentConstraint"),
    "an aim constraint whose node hangs": made("aimConstraint"),
    "normal constraint on meshes": made("normalConstraint"),
    "several targets one of which weighs less than none": "test_maya_scene_trip.py: ma_past_ends",
    "a point, orient or scale constraint that skips an axis": made("pointConstraint|orientConstraint|scaleConstraint"),
    "an aim constraint, or one of those two, that skips": made("aimConstraint"),
    "two nodes that aim at each other": (made("aimConstraint")[0],),
    "a parent and a scale constraint to the same targets": (*made("parentConstraint", "scaleConstraint"), wired(r"w\d+|[^\"]*W\d+", r"w\d+|[^\"]*W\d+")),
    "an orient and a scale constraint to the same targets": made("orientConstraint", "scaleConstraint"),
    "a `wtAddMatrix` of what each target does": (*made("wtAddMatrix"), wired(r"[^\"]*", "opm")),
    "an aim that holds its up only while": (*made("aimConstraint"), wired("ocr?|[^\"]*", "wut")),
    "an expression, over the bone's own channels": f"{BLENDER}: inherit_scale",
    "*Offset Parent Matrix*, still": r'"\.opm" -type "matrix"',
    "geometry constraint on one mesh": made("geometryConstraint", "mesh"),
    "geometry constraint on one NURBS surface": made("geometryConstraint", "nurbsSurface"),
    "a geometry constraint beside a point": made("geometryConstraint", "pointConstraint"),
    "geometry constraint on one curve": made("geometryConstraint", "nurbsCurve"),
    "an expression that works out the constraint's own math": f"{BLENDER}: LOCKED_TRACK",
    "a `network` node linked to the node": f"{BLENDER}: mute",
    "an aim whose up is its target's own Z": "test_constraint_trip.py: use_target_z",
    "the up of an aim, a path or a spline IK whose object is gone": made("aimConstraint|motionPath"),
    "pair blend": made("pairBlend"),
    "one weight for some axes": made("pairBlend"),
    "a pair blend, or keys on some axes, over a motion path": made("pairBlend", "motionPath"),
    "animation layer": made("animLayer"),
    "scale constraint with several targets": made("scaleConstraint"),
    "scale constraint whose node or target": made("scaleConstraint"),
    "animation layer over a constraint": made("animLayer", "(point|orient|parent)Constraint"),
    "animation layer over a motion path": made("animLayer", "motionPath"),
    "animation layer over a channel that a driven key": made("animLayer", "animCurveU[LAU]"),
    "an animation source of the Time Editor": made("timeEditorAnimSource"),
    "a clip on a Time Editor track": made("timeEditorClip"),
    "a muted track or clip": "test_clips_trip.py: mute",
    "an animation source that shares": made("timeEditorAnimSource"),
    "keys parked in Key Stash": "test_clips_trip.py: stash",
    "motion path, its node at the top": made("motionPath"),
    "motion path into the *Offset Parent Matrix*": made("motionPath", "composeMatrix"),
    "keys on *Front Twist*": (*made("motionPath"), wired("o", "ft")),
    "a motion path's *U Value* through a driven key": (*made("motionPath"), wired("o", "u")),
    "motion path with a bank": (*made("motionPath"), r'"\.b" yes;'),
    "a `pointOnCurveInfo` that places a node": made("pointOnCurveInfo"),
    "a `nearestPointOnCurve`": made("nearestPointOnCurve"),
    "a number of such a place": made("curveInfo"),
    "a rivet": made("follicle"),
    "a follicle on a NURBS surface": made("follicle", "nurbsSurface"),
    "a `uvPin` on a NURBS surface": made("uvPin", "nurbsSurface"),
    "a `uvPin` or a `proximityPin` on a mesh": made("proximityPin"),
    "IK handle, spline IK": made("ikHandle", "ikSplineSolver"),
    "a single-chain IK handle": made("ikSCsolver"),
    "an IK handle over the joints above the last": (*made("ikHandle", "orientConstraint"),),
    "an IK handle's own pole vector": (*made("ikHandle"), r'"\.pv" -type'),
    "IK of three joints or more": made("ikHandle"),
    "an aim constraint whose *Offset*": "test_ik_trip.py: ik_stretch",
    "an IK's limits on its first joint": (*made("ikHandle", "joint"), r'"\.mr[xyz]e" yes'),
    "an IK's twist that moves": (*made("ikHandle"), wired("[^\"]*", "twi")),
    "a spline IK, *Root on Curve* off": "test_ma_rigging.py: rootOnCurve",
    "a spline IK that Blender's own cannot match": made("ikSplineSolver"),
    "a spline IK's roll": (*made("ikHandle"), wired("[^\"]*", "rol")),
    "IK or spline IK blend under 1": (*made("ikHandle"), wired("[^\"]*", "ikb")),
    "an IK handle whose second joint": f"{BLENDER}: pole_angle",
    "two handles over joints they share": f"{BLENDER}: chain_count=2",
    "a wire, a driven key, math or an expression that sets an attribute of a shape": made("spotLight|pointLight"),
    "what the scene's time drives": made("expression"),
    "a constraint's weight, a motion path's position": (wired("[^\"]*", r"w0"),),
    "a rig's number on an attribute that holds whole numbers": r'-at "(enum|bool|long|short)"',
    "the math nodes a rig is made of": made("plusMinusAverage"),
    "an attribute of a `network` node that": made("network"),
    "math over a node's three sizes": f"{BLENDER}: SCALE_AVG",
    "expression": made("expression"),
    "matrix network": made("multMatrix"),
    "`composeMatrix`, `fourByFourMatrix`": made("fourByFourMatrix"),
    "`aimMatrix`, `blendMatrix`": made("aimMatrix"),
    "`addMatrix`, `wtAddMatrix`": made("addMatrix"),
    "a `decomposeMatrix` wired into every channel": (*made("decomposeMatrix"), wired("osh[^\"]*", "sh[^\"]*")),
    "where one node stands, read by another": made("distanceBetween"),
    "the angle between two nodes": f"{BLENDER}: ROTATION_DIFF",
    "any other node that sets a channel": "test_rig_graph.py: no other",
    "HumanIK character": made("HIKCharacterNode"),
}

#: Node types the reader works by, or the page names, that no case has, and what holds each instead, or why nothing does.
NODES = {
    **dict.fromkeys(("bump2d", "gammaCorrect", "colorCorrect", "remapHsv", "aiNormalMap"), "test_ma_file.py"),
    "aiStandardSurface": "test_ma_materials.py",
    **dict.fromkeys(("StingrayPBS", "usdPreviewSurface"), "test_fbx_media.py"),
    **dict.fromkeys(("projection", "stencil", "luminance", "remapColor", "aiColorCorrect", "aiMultiply"), "no case yet: read as the picture behind it"),
    **dict.fromkeys(("rgbToHsv", "floatComposite", "floatCorrect", "floatMask", "frameCache", "surfaceInfo"), "no case yet: a known issue, what one sets is baked and the log says so"),
    **dict.fromkeys(("clipLibrary", "dagContainer", "renderSetupLayer"), "no case yet: named as left behind as the rest of ``MaUnread.KEPT`` are (``ma_left_behind``)"),
    "animBlendNodeTime": "no case yet: an animation layer over a number of time",
    "time": "each scene has one, and names it by a selection",
}


def text_of(name):
    return "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "blendertk" / "tests" / name, ROOT / "pythontk" / "tests" / name) if path.exists())


try:
    import pythontk as ptk
    from ma_cases import MaCases
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    page = (ROOT / "pythontk" / "docs" / "reference" / "formats" / "scene_conversion.md").read_text(encoding="utf-8")
    tables = page[page.index("\n## Objects and places") : page.index("\n## The marks")]
    rows = [line.strip("|").split(" | ")[0].strip() for line in tables.splitlines() if line.startswith("| ") and not line.startswith("| Maya | Blender")]
    cases = {path.name[: -len(".ma.gz")]: MaCases.source(path.name[: -len(".ma.gz")]).decode("utf-8", "replace") for path in MaCases.FIXTURES.glob("*.ma.gz") if not path.name.startswith("ref_")}
    trip = text_of(BLENDER)
    scenes = [ast.get_source_segment(trip, node) for node in ast.parse(trip).body if isinstance(node, ast.FunctionDef) and node.decorator_list]

    def holds(says):
        """Whether one case, scene or suite has all that *says*."""
        file, colon, pattern = says.partition(": ") if isinstance(says, str) else ("", "", says)
        if colon and file.endswith(".py"):
            return any(re.search(pattern, text) for text in (scenes if file == BLENDER else [text_of(file)]))
        wanted = [re.compile(one, re.M) for one in ((says,) if isinstance(says, str) else says)]
        return any(all(one.search(text) for one in wanted) for text in cases.values())

    known = {row: max((words for words in ROWS if row.startswith(words)), key=len, default="") for row in rows}
    unknown = [row[:90] for row, words in known.items() if not words]
    check("each row of the page's tables is known by what a case that holds it says", not unknown, unknown)
    gone = [words for words in ROWS if words not in known.values()]
    check("and what is known is a row of the page", not gone, gone)
    empty = [words for words in known.values() if words and not holds(ROWS[words])]
    check("each row has a case, or a suite, that says so", not empty, empty)

    types, computes = ptk.MaText.new().types, ptk.MaEval(ptk.MaText.new())._computes
    has = {kind for text in cases.values() for kind in re.findall(r"^createNode (\w+)", text, re.M)}
    has |= {above for kind in has if kind in types for above in types.kinds(kind)}
    works_by = {kind for name in ("MATH", "MATRICES", "BLENDS", "PASSES", "THROUGH", "SOLVERS", "CONVERSIONS") for kind in getattr(MaRigReading, name, ())}
    works_by |= {*computes, *ptk.MaUnread.KEPT, *ptk.MaMaterials.NODE_TABLE, *(word for word in re.findall(r"`(\w+)`", page) if word in types)}
    none = sorted(kind for kind in works_by if kind in types and kind not in has and kind not in NODES)
    check("each kind of node the reader works by, or the page names, is in a case", not none, none)
    needless = sorted(kind for kind in NODES if kind in has)
    check("and none is left to another suite that a case has", not needless, needless)
    unsaid = sorted(kind for kind, by in NODES.items() if by.endswith(".py") and kind not in text_of(by))
    check("each of those is in the suite it is left to", not unsaid, unsaid)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
