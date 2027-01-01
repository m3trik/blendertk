# coding=utf-8
"""A scene Maya wrote, there and home twice, held to what Maya plays of it: each node stands
where Maya puts it in Blender and in the file that goes home, nothing is baked, each kind of rig
node comes home as many as it left, and each constraint holds its node off by what it did.

A scene is two files in ``pythontk/tests/fixtures``: ``<name>.ma.gz``, and in ``<name>.json.gz``
what Maya plays, ``{frame: {node: its world by rows then its rotate pivot in the world, or a plug:
its value, or <a mesh>.points: where Maya draws its points, or .smooth: those its smooth mesh
preview does, where .points are its cage's, or <a surface, or a curve, or its shape>.cv: where the points of a NURBS
one are, which say where each place of it is, or <a node whose pivots play>.pivots: its rotate and its
scale pivot in the world, no rotate pivot then in its own row}}``, and under ``moved``, by the channel a hand moved at
the first frame, how it all stood then. A new one is those two and a row of :data:`SCENES`.

Run: blender -b --factory-startup --python blendertk/tests/test_maya_scene_trip.py
All cases go as one scene (``ma_cases.py`` joins them, each its nodes in a namespace of its own, and
writes that scene for a person to open), those whose file says something else of all of its scene (up
along Z, its units, its rate, the frame it opens at) as one more each (``MaCases.wholes``); those named after ``--`` go by
themselves. A red line names its case.

With ``MAYA_SCENE_HOMES`` naming a folder, the scene is left there too, as it was, as each lap
brought it home and with what it was held to (``whole.0.ma``, ``.1``, ``.2``, ``.json``; one that goes
alone by its own name), for real Maya to open (``m3trik/tests/rig_transfer/test_scene_homes.py``).
"""

import logging
import itertools
import json
import math
import operator
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter, defaultdict
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
sys.path.insert(0, os.path.join(ROOT, "pythontk", "tests"))
from ma_cases import MaCases  # noqa: E402
from marks import Marks  # noqa: E402
from notices import Notices  # noqa: E402
from rig_words import RigWords  # noqa: E402

#: Each scene: the kinds of node that come home as many as they left, by the start of the kind's
#: name (after a dash, one it holds none of, and no home may), what of it is not held to its size
#: and turn in Blender (what aims stretches along another axis; an object's own matrix lacks the
#: shear it carries), and what Blender stands otherwise (a known issue).
SCENES = {
    # What each way of saying which way is up turns to: aims, paths, spline chains, by Y and by Z.
    # (Bug, fixed 2026-12-23: one solve that could not be built took all that read its lead.)
    "ma_upward_y": (("Constraint", "motionPath", "ikHandle"), ()),
    "ma_upward_z": (("Constraint", "motionPath", "ikHandle"), ()),
    # Bug, fixed 2026-12-23: a joint an offset parent matrix places, whose own rotate a node
    # reads, was read on the axes its bone had landed with: 5 cm off, its whole rig baked.
    "ma_placed_reads": (("transform", "joint", "locator", "multMatrix", "multiplyDivide", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a constraint that mixes three turns or more, or two that come to stand
    # more than half a turn apart, or goes the longest way or whichever it last did, came baked.
    "ma_many_turns": (("Constraint", "pairBlend", "animCurve"), ()),
    # Bugs, fixed 2026-12-24: what a constraint turns under a parent sized unevenly or mirrored, or
    # turns by a target that hangs so, came baked: a turn read off a whole matrix leans there. So did
    # the way home of a joint that takes its parent's uneven size, turned by an orient constraint.
    "ma_leaning": (("Constraint", "animCurve", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-24: a turn mixed with a node's own keys, or added to by its layers, goes
    # angle by angle: it was mixed another way between, and went by other angles than Maya's wherever
    # those are not the ones nearest none (a target past a quarter turn, or past a half).
    "ma_angles": (("Constraint", "pairBlend", "animLayer", "animBlendNode", "animCurve", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-24: an aim mixed with a node's own keys or added to by its layers came baked,
    # as did one with no up that is taken in part, lets go, or turns a joint that has an orient.
    "ma_aims_apart": (("Constraint", "pairBlend", "animLayer", "animBlendNode", "animCurve", "transform", "joint"), ()),
    # Bug, fixed 2026-12-24: an aim with no up, or under layers, on a joint whose parent's bone points
    # off its joint's axes counted from the bone's, and came baked.
    "ma_aims_pointed": (("Constraint", "pairBlend", "animLayer", "animBlendNode", "animCurve", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-24: a size a constraint gives came baked with a second target, an offset, a
    # weight that lets go or layers over it, and one on a joint turned off its axes moved what hung
    # there, up to 2.2 cm. One a joint sets aside was divided by it on its way home.
    "ma_sizes": (("Constraint", "animLayer", "animBlendNode", "animCurve", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-26: a constraint came baked where Maya counts a size, or a mirror, that a joint of it
    # sets aside, or counts it where the joint does not, on a bone bound mirrored too; so did one sized by a node whose parent's bone
    # points off its joint, or of an object on a bone, or that goes by the angles of a joint landed as a
    # quaternion; and a joint skewed by a sized joint further up stood square, both ways.
    "ma_sizes_aside": (("Constraint", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-23: a transposed matrix, and one that turns in an order a number says, came
    # baked. (Such a turn comes home as one about each axis in turn, as any order but xyz does.)
    "ma_any_order": (("transposeMatrix", "pickMatrix", "decomposeMatrix", "transform", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: what rides a mesh (a follicle, a point on poly constraint) came baked,
    # and a mesh's Quad Split was counted where Maya does not count it.
    # Bugs, fixed 2026-12-23: the usual stretch, its root pinned to the limb's own first joint, was a
    # loop and came baked, as did what the Distance Tool, plain numbers and a distance straight into
    # a channel drive; the end of an IK chain lost its own keys; and one angle of two turns' mean was
    # each turn's mixed, up to 0.6 degrees off. (The tool's drawing is left out, a locator there.)
    "ma_stretches": (("Constraint", "ikHandle", "animCurve", "transform", "joint"), ()),
    # Bug, fixed 2026-12-23: a piston, two ends that face each other, each stood on its pin by a point
    # constraint, came baked where an end carried anything or was a joint, and one that did not was
    # turned by a stand-in, a mesh there left as it was.
    "ma_pistons": (("Constraint", "animCurve", "transform", "joint", "locator", "mesh"), ()),
    # Bug, fixed 2026-12-24: of two controls that face each other, with no keys, one was dead: moved by
    # hand in Blender, what faces it, stands between them or rides the other stayed where it was.
    # Bugs, fixed 2026-12-24: so did one that is aimed in part, in a loop or in none; and one turned in
    # part by the other came home baked; and what reads an angle of one a constraint turns, past half
    # a turn too, read what the import left there for good.
    "ma_facing": (("Constraint", "animCurve", "transform", "joint", "locator", "mesh", "nurbsCurve", "skinCluster", "decomposeMatrix"), ()),
    # Bugs, fixed 2026-12-25: what reads an angle of one a constraint turns in part, or by a weight
    # keyed to nothing, read another set of angles past half a turn; what reads one of a bone came
    # baked there; and a constraint that skips an axis of a node at the top of the file did always.
    "ma_angles_read": (("Constraint", "pairBlend", "animCurve", "transform", "joint", "locator"), ()),
    # Bug, fixed 2026-12-26: what reads an angle of a joint that sets its parent's uneven size aside
    # read it bent by that size, a face's corrective shape at 0.94 where Maya has it at 0.51.
    "ma_angles_sized": (("Constraint", "animCurve", "transform", "joint", "locator"), ()),
    "ma_rivets": (("follicle", "pointOnPolyConstraint", "geometryConstraint", "animCurve", "transform", "locator", "mesh"), ()),
    # Bug, fixed 2026-12-23: a joint that rides a mesh other joints of its skeleton bend came baked,
    # as one that reads itself, and what else rode that mesh with it.
    "ma_rivets_under": (("follicle", "pointOnPolyConstraint", "multMatrix", "animCurve", "transform", "locator", "mesh"), ()),
    "ma_rivets_bones": (("follicle", "pointOnPolyConstraint", "animCurve", "transform", "joint", "locator", "mesh", "skinCluster"), ()),
    # Bugs, fixed 2026-12-28: what rides several meshes at once, by weights that play too; what comes
    # to stand off the map of its mesh, or is let go by its weights; and what rides a flat face of
    # more than four corners (a can's lid, a cut plate) came baked.
    "ma_rivets_mixed": (("follicle", "pointOnPolyConstraint", "normalConstraint", "animCurve", "transform", "joint", "locator", "mesh", "skinCluster"), ()),
    # Bug, fixed 2026-12-29: so did what rides a bent face of five corners or more, which Maya cuts
    # into triangles by a rule of its own, still or bent by a skin; one keyed onto such a face was not named.
    "ma_rivets_faces": (("follicle", "pointOnPolyConstraint", "animCurve", "transform", "joint", "mesh", "skinCluster"), ()),
    # Bugs, fixed 2026-12-29: one told not to rest came baked for any key of its place, though it is
    # never let go of; and one mixed with its node's keys angle by angle rested by other angles,
    # an orient, an aim and a normal constraint too.
    "ma_rivets_rests": (("Constraint", "pairBlend", "animCurve", "transform", "locator", "mesh"), ()),
    # Bugs, fixed 2026-12-29: what is built before a ride and reads its node's turn (a matrix's math, an
    # expression with a loop, the twist of an IK) came baked, the ride with it, where that is turned
    # from its mesh or may let go; and one let go past half a turn was read at the angles it is spelled by there.
    "ma_rivets_read": (("Constraint", "composeMatrix", "multMatrix", "expression", "ikHandle", "animCurve", "transform", "joint", "locator", "mesh"), ()),
    # Bugs, fixed 2026-12-24: what rides a mesh more than one skin bends (blend shapes before it, a
    # lattice, a bend, a cluster) stood still, both ways; a cluster itself was left out.
    "ma_rivets_deformed": (
        ("follicle", "pointOnPolyConstraint", "uvPin", "blendShape", "skinCluster", "ffd", "lattice", "baseLattice", "nonLinear", "cluster", "clusterHandle", "animCurve", "transform", "joint", "locator", "mesh"),
        ("pullHandle", "tugHandle"),
    ),
    # Bug, fixed 2026-12-23: what a ``uvPin`` places on a mesh (Maya's own Rivet makes one) stood at
    # the world's origin, unsaid, and its rig came baked.
    "ma_pins": (("uvPin", "transform", "joint", "locator", "mesh", "skinCluster", "blendMatrix", "decomposeMatrix", "animCurve"), ()),
    # Bug, fixed 2026-12-23: so did what a ``proximityPin`` places. (One of its nodes places
    # two things: ``test_rivet_trip.py`` counts them.)
    "ma_carried": (("transform", "joint", "locator", "skinCluster", "animCurve"), ("cone_input",)),
    # Bugs, fixed 2026-12-23: a motion path that moves two nodes moved the first alone, and an aim
    # whose up object was deleted rolled over: Maya plays on by the matrix the object left.
    "ma_shared_path": ((), ()),
    "ma_lost_up": (("Constraint", "motionPath", "animCurve"), ()),
    # Bug, fixed 2026-12-23: a motion path into an offset parent matrix, over a node's own keys, was
    # read as one into its own channels, and came baked: at the top, under what moves, by a share.
    # (A path two nodes ride comes home as one for each, and a turn beside one as a matrix's own.)
    "ma_paths_over": (("blendMatrix", "transform", "joint"), ()),
    # Bug, fixed 2026-12-27: what takes its place from a point of a curve came baked: a lid's locators
    # and the joints aimed at them, a rope's frames of the way it runs and its normal, a cable's joints
    # each aimed at the next, a place brought into its parent's space four ways, a slider keyed or driven.
    "ma_curve_points": (
        ("pointOnCurveInfo", "Constraint", "nurbsCurve", "animCurve", "transform", "joint", "locator"),
        ("lid_crv_ctl1", "rope_ctl1", "cable_ctl1", "way_ctl1", "rail_ctl1"),
    ),
    # And what takes it from the nearest point, or reads how far along that is, or how long the curve
    # is up to a place; and a curve read in its own space.
    "ma_curve_points_found": (("nearestPointOnCurve", "pointOnCurveInfo", "motionPath", "animCurve", "transform", "joint"), ("track_ctl1", "own_ctl1", "hose_ctl1")),
    # Bug, fixed 2026-12-27: a curve a wire bends arrived still, so what stands on it was up to 3 cm off.
    "ma_wired_curves": (("wire", "cluster", "pointOnCurveInfo", "Constraint", "joint"), ("lid_coarse_ctl1",)),
    # And a mesh one bends came without it: two that cross, every setting of theirs said and painted, under
    # a group that moves; a closed one after a skin, its envelope keyed; one a skin bends, its base moved.
    "ma_wired_meshes": (("wire", "cluster", "skinCluster", "joint", "animCurve"), ("brow_in_ctl1", "brow_out_ctl1")),
    # Bug, fixed 2026-12-30: a point by a corner, or by the end, of a wire of the 1st degree stood up to 0.24 cm off.
    "ma_wired_lines": (("wire", "cluster", "parentConstraint", "animCurve"), ("fold1", "tip")),
    # Bug, fixed 2026-12-30: by the seam of a closed one, by a short piece of it, and by a point it has twice, up to 4.4 cm off;
    # and a curve with keyed points, its pivot off its origin, was drawn off by as much, 30 cm here.
    "ma_wired_rings": (("wire", "cluster", "parentConstraint", "animCurve"), ("rim", "ring1", "hem2")),
    # Bug, fixed 2026-12-30: a node at the place of a curve nearest to what a matrix network works out went home baked.
    "ma_stood_near": (("nearestPointOnCurve", "multMatrix", "animCurve", "transform"), ()),
    # Bug, fixed 2026-12-31: a run along a curve, or a spline IK, whose up goes by what a matrix network works out was baked.
    **{f"ma_stood_{name}": ((kind, "multMatrix", "animCurve", "transform"), ()) for name, kind in (("path", "motionPath"), ("spline", "ikHandle"), ("apart", "motionPath"))},
    # Bug, fixed 2026-12-28: a mesh or a curve a soft modification bends arrived without it: one with a handle that
    # plays, one under a control of a turned group, one bound to what a skin moves with a center and a radius that play,
    # one along two axes by a curve of four stops, one that takes all alike; and a curve with what stands on it.
    "ma_soft_mods": (("softMod", "softModHandle", "skinCluster", "blendShape", "pointOnCurveInfo", "Constraint", "joint", "animCurve"), ("cheek_softHandle", "cheek_ctl", "nose_ctl", "fin_ctl", "cord_ctl")),
    # Bugs, fixed 2026-12-24: Blender starts a closed Bezier curve at its last point, so what ran
    # along one of Maya's began a span off; and keys that run past the ends of a way, where Maya's
    # stands still, took it on in Blender: both came baked.
    "ma_path_ends": (("motionPath", "bezierCurve", "nurbsCurve", "transform", "locator", "animCurve"), ()),
    # Bug, fixed 2026-12-24: a curve clusters hold, or a blend shape bends, stood still in Blender, and
    # what ran down it, or lay along it as a spine does, came baked. One of them moves itself.
    "ma_held_curves": (("motionPath", "ikHandle", "cluster", "clusterHandle", "blendShape", "nurbsCurve", "transform", "joint", "animCurve"), ()),
    # A cluster that takes a share of its points, or as much as its envelope plays: a hook a share.
    "ma_held_in_part": (("motionPath", "cluster", "clusterHandle", "nurbsCurve", "transform", "animCurve"), ()),
    # Bugs, fixed 2026-12-22: a bone rests at no size and said its joint at none, so what read or
    # moved a joint its skin was bound to at a size of its own was off by it, and came baked.
    "ma_bound_sizes": (("Constraint", "ikHandle", "multMatrix", "decomposeMatrix", "animCurve", "skinCluster"), ("aimed",)),
    # Bugs, fixed 2026-12-22: a place, a turn or a size read in another node's frame, a twist, a
    # quaternion and a matrix aim were each opaque, or read in a frame they were not told in.
    # (A quaternion node's math comes home as an expression's.)
    # What is read in ways few rigs do: an angle as a length and a length as an angle, a compound at
    # once, a node's second place, and layers whose weight is keyed over less than they are.
    "ma_odd_reads": (("transform", "locator", "decomposeMatrix", "animLayer"), ()),
    # Bugs, fixed 2026-12-26: a node in a still offset parent matrix, at the top, taking nothing of its
    # parent or under one, was keyed on every frame, came home in channels not its own, or moved
    # with the parent it ignores.
    # (No bone rests in one that sizes or skews, so such a joint stands there with no skew: a known issue.)
    "ma_still_frames": (("transform", "joint", "locator", "animCurve"), ("sized_joint", "sheared_joint")),
    # Bug, fixed 2026-12-27: a control or a joint a rig moves, its own channels in a still offset parent
    # matrix that turns, mirrors or skews: the rig counted them from what the node hangs in, so half
    # were baked, and one at the file's top, keyed for it, landed a hundred times too large.
    # (Which of two spellings of a turn a mirror gives Maya picks by its last digit: none is mixed here.)
    "ma_framed_controls": (("Constraint", "pairBlend", "transform", "joint", "locator", "animCurve"), ()),
    # Bug, fixed 2026-12-27: a chain of joints each sized unevenly, whose live offset parent matrices alone
    # take those sizes back, stands squeezed all but flat without them: noise was keyed into it, its rig baked.
    "ma_squeezed_chain": (("transform", "joint", "locator", "animCurve", "multMatrix", "multiplyDivide"), ()),
    "ma_on_joints": (("Constraint", "transform", "joint", "locator", "animCurve", "multMatrix", "blendMatrix", "decomposeMatrix", "motionPath"), ()),
    "ma_place_reads": (("aimMatrix", "blendMatrix", "distanceBetween", "animCurveT"), ()),
    # Bugs, fixed 2026-12-23: a number of a constraint's own that a rig drives (a weight, a path's
    # position or twist, a node's share) landed on a locator beside it and came home as one more,
    # two constraints on one node were told as one, and a driven key from 0 to 1 lost its ends.
    "ma_driven_numbers": (("Constraint", "motionPath", "pairBlend", "animCurve", "locator", "transform", "joint"), ()),
    # Bugs, fixed 2026-12-23: in a file in inches or in radians (both, here) a constraint's offset,
    # a path's keys, an expression's numbers and a matrix's were each told in another unit, and a
    # driven key over a length, or math on one, was opaque: its rig stood off, and came baked.
    "ma_units": (("Constraint", "motionPath", "ikHandle", "joint", "locator", "transform", "animCurve", "skinCluster"), ()),
    # Bug, fixed 2026-12-23: what the scene's own time drives was opaque both ways, and came baked.
    # (An expression of several outputs comes home as one a channel, as a Blender driver is.)
    "ma_clock": (("Constraint", "motionPath", "animCurve", "transform"), ()),
    # Bugs, fixed 2026-12-23: an animation layer that weighs, takes the place of what is under it
    # or is muted played as if it added whole, and one over a constraint had its rig baked. (Saved
    # at frame 11: an IK joint's rest was read off the first.)
    "ma_anim_layers": (("Constraint", "ikHandle", "animLayer", "animBlendNode", "pairBlend", "animCurve", "joint"), ("hip",)),
    # Layers over aims, scale and parent constraints, taken whole and in part.
    "ma_layered_rigs": (("Constraint", "animLayer", "animBlendNode", "pairBlend", "animCurve", "transform"), ()),
    # Bugs, fixed 2026-12-23: most of Maya's math nodes were opaque and baked their rig, some
    # played another number (a quotient by nothing, a reversed range, limits that cross), and a
    # shear was read by no driver. (The newer nodes come home as the older one of the same rule;
    # where a choice picks an empty input the truth is what a file opened at that frame plays.)
    "ma_math_nodes": (("transform", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a matrix of numbers, of some parts of another, of several parents or
    # of a driven choice was opaque and baked its rig, and a joint pointed down its chain under
    # another so took its offset parent matrix in the wrong axes. (They come home as the node of
    # the same rule Blender's say: a parent or a choice as the blend it is.)
    "ma_matrix_nodes": (("transform", "joint", "pickMatrix", "fourByFourMatrix", "decomposeMatrix", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a tree read a node's world as a place, a turn and a size, which hold
    # no shear, and blended two by Blender's own split, which turns a sheared one another way: what
    # followed a node or a joint under an unevenly scaled group was baked, with its whole rig.
    "ma_sheared_places": (("transform", "joint", "multMatrix", "blendMatrix", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a node its whole matrix is wired into (translate, rotate, scale and
    # shear) was read a number at a time, twelve drivers its shear had no channel for: sheared, it
    # came baked, and what hung under it stood elsewhere.
    "ma_matrix_constraint": (("transform", "decomposeMatrix", "multMatrix", "animCurve"), ()),
    # Bug, fixed 2026-12-23: what a node with a shear of its own holds came home keyed where that
    # shear plays, and farther off each lap. Here it follows the shear as it stood when it landed.
    "ma_own_shear": (("transform", "animCurve"), ("skew", "still"), ("skew_kid", "skew_kin")),
    # Bug, fixed 2026-12-23: a matrix rig read a node with a shear of its own without it.
    "ma_shear_read": (("transform", "-decomposeMatrix", "animCurve"), ("lead",)),
    # Bugs, fixed 2026-12-24: two driven keys on one channel (a ``blendWeighted``), a key curve whose
    # time another gives, one over math or read by math, and a stepped one were opaque and came
    # baked, or played by the scene's time, unsaid. (Such a warp comes home as the driven keys it is.)
    "ma_driven_keys": (("blendWeighted", "animCurve", "multiplyDivide", "plusMinusAverage", "transform", "locator"), ()),
    # Bugs, fixed 2026-12-24: a bent ramp came baked, and one three channels read as three.
    "ma_ramps": (("remapValue", "transform", "animCurve"), ()),
    # Bugs, fixed 2026-12-24: a still offset parent matrix came home in its node's own channels, a
    # joint one places without its Segment Scale Compensate, and what sizes such a joint baked.
    "ma_own_frames": (("transform", "joint", "locator", "composeMatrix", "multMatrix", "animCurve"), ()),
    # Bug, fixed 2026-12-24: a spline chain whose curve clusters move ran by the curve as it was
    # drawn, unsaid.
    "ma_clusters": (("cluster", "ikHandle", "transform", "joint", "locator", "animCurve"), ()),
    # Bugs, fixed 2026-12-24: a constraint's weight, how much a node takes of one, an IK's blend and
    # twist and a path's place played by the scene's time where a time warp of their own tells it;
    # and nothing played by the scene's own Time Warp. (That one is played into the keys, and said.)
    "ma_channel_warps": (("Constraint", "ikHandle", "motionPath", "transform", "joint", "locator", "animCurve"), ()),
    "ma_time_warp": (("Constraint", "transform", "locator"), ()),
    # Bug, fixed 2026-12-28: a Time Warp with no keys, by which Maya's clock stands at 0, was no warp.
    "ma_still_clock": (("transform", "locator"), ()),
    # Bug, fixed 2026-12-28: the still parts of a vector wired whole came home as expressions.
    "ma_still_parts": (("transform", "locator", "-expression", "-animCurveTU"), ()),
    # Regressions, fixed 2026-12-29: a number nothing moves, given by way of a node, was dropped where
    # no channel reads it: a constraint lost its weight, a path its place, and what it hid was shown.
    "ma_still_feeds": (("transform", "locator", "nurbsCurve", "Constraint", "ikHandle", "motionPath", "-expression", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a chain whose end no joint stands at came baked in a mirrored half.
    "ma_tips_mirrored": (("joint", "ikHandle", "ikEffector", "skinCluster", "animCurve"), ()),
    # Bug, fixed 2026-12-29: what a control, or keys, moves by way of an attribute of a network node (a
    # constraint's weights, a switch, a place, a matrix) came baked, with all the rig it was part of.
    "ma_passed": (("transform", "Constraint", "reverse", "condition", "pointLight", "-multiplyDivide", "-expression"), ()),
    # Bugs, fixed 2026-12-28: under an uneven or mirrored size a leg whose twist is keyed or driven came
    # baked, and so did one whose first joint sets that size aside, twisted or not, up to 21 degrees off.
    "ma_legs_sized": (("joint", "ikHandle", "transform", "animCurve"), ()),
    # Bug, fixed 2026-12-25: what Maya turns as a quaternion was played by the scene's bare frames.
    "ma_warped_turns": (("transform",), ()),
    # Bugs, fixed 2026-12-25: what goes by a time a person's own attribute holds came baked where
    # it is wired with no math on it, and came home on the scene's own clock.
    "ma_person_times": (("transform", "animCurve"), ()),
    # Bug, fixed 2026-12-25: what goes by a turn's axis and angle stood still.
    "ma_axis_angles": (("transform", "locator"), ()),
    # Bug, fixed 2026-12-25: a network too long, or too deep, for one expression came baked: many nodes
    # in a row, or a few that each read what is before them several times.
    "ma_long_networks": (("transform", "locator"), ()),
    # Bug, fixed 2026-12-23: matrices added, or summed by their weights, were opaque and baked.
    "ma_matrix_sums": (("transform", "wtAddMatrix", "addMatrix", "-passMatrix", "animCurve"), ("parted",)),
    # Bugs, fixed 2026-12-23: a joint one axis of which is switched off was turned about it by its
    # IK (up to 30 degrees off, unsaid); a limited first joint not pointed down its chain came
    # baked; and four joints as far off their line either side bent the other way at home.
    "ma_ik_axes": (("joint", "ikHandle", "ikEffector", "animCurve"), ()),
    # An axis kept off its rest: of a pole's knee, and of the first joint of a single chain.
    "ma_ik_axes_held": (("joint", "ikHandle", "ikEffector", "animCurve"), ()),
    # Bug, fixed 2026-12-24: chains of two bones to five, their joints turned any way, folded past
    # the first of their bends, opened past their rest or held by limits, stood up to 6 cm off.
    "ma_deep_folds": (("joint", "ikHandle", "ikEffector", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a chain its handle's own turn holds (Maya's single chain solver: a
    # foot's ball and toe) was bent by Blender's solver, which heeds no turn, up to 29 degrees off
    # and unsaid; a lone joint under Maya's default one came home an aim, turned over by its
    # twist; and what hangs under a joint of a chain that was oriented by nothing turned with the
    # bone's own axes, up to 169 degrees off. Each joint here holds a node beside it, which shows it.
    "ma_turned_ik": (("joint", "ikHandle", "ikEffector", "Constraint", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: a skinned mesh its own transforms move too (its group keyed, itself
    # moved since the bind, bound where it did not stand) stood by its skin alone, up to its whole
    # move off; a skin that counts from a node (*Relative Space*: Custom) came home without its
    # wire, meters off; one that counts from its mesh came home on a node of 100 times its size;
    # one over joints of two groups was evened over each alone; and the shear of a mesh came baked.
    # (The usual geometry group stands with its rig here, and its mesh where its joints have it.)
    "ma_moved_skins": (("transform", "joint", "skinCluster", "animCurve"), ("own", "still", "usual_geo"), ("still", "usual_geo")),
    # Bug, fixed 2026-12-26: a skinned mesh beside a rig group moved, turned and sized since the bind
    # took that group's place, turn and size into its own channels, and was bound otherwise at home; a
    # hand that moved the group in Blender left the mesh behind. (The tube stands where its skeleton
    # has it there, its channels its own.)
    "ma_sized_skins": (("transform", "joint", "skinCluster", "ikHandle", "animCurve"), ("a_tube", "b_tube", "c_tube", "d_tube"), ("a_tube", "b_tube", "c_tube", "d_tube")),
    # Nodes laid on a surface under groups turned and sized, some with a pivot moved, what they follow keyed.
    "ma_laid_keyed": (("Constraint", "animCurve", "transform", "mesh"), ()),
    # Bug, fixed 2026-12-26: a constraint to a copy of a group (an instance, not the first of it) was
    # read as one to the first, and came baked.
    "ma_instanced_target": (("Constraint", "animCurve"), ()),
    # Bugs, fixed 2026-12-26: a stretching limb with FK, IK and a twist under a mirrored control bent
    # to the other side of its pole, its hand and twist leant, and all of it came baked.
    "ma_mirrored_limb": (("joint", "ikHandle", "Constraint", "animCurve"), ()),
    # A leg of three joints under a mirrored group, its hock's control placed by the foot of a second
    # chain: a control that copies a mirrored turn came half a turn round, and the whole leg baked.
    "ma_mirrored_leg": (("joint", "ikHandle", "Constraint", "animCurve"), ()),
    # What no other scene holds: an aim whose up is the scene's, a vector's or an object's, its
    # two targets by keyed weights; IK by ``ik2Bsolver``; a turn and a size read out of a matrix.
    # (They come home as the usual IK solver's, and as ``decomposeMatrix``.)
    "ma_more_kinds": (("Constraint", "ikHandle", "joint", "transform", "locator", "animCurve"), ()),
    # Bugs, fixed 2026-12-23: what hangs under a group mirrored by its size (the other half of a rig)
    # came home under one that is not, its joints 180 degrees off their axes and its IK baked; and a
    # turn read off a mirrored control was up to 180 degrees off in Blender.
    "ma_mirrored": (("Constraint", "transform", "joint", "ikHandle", "skinCluster", "nurbsCurve", "animCurve"), ()),
    # Bug, fixed 2026-12-24: a mesh shown smooth landed as its cage, unsaid. Here a skinned one, one
    # of blend shapes drawn in two places, one in Maya's older way whose hard edges stay hard, each
    # at a level of its own, and one whose preview is off.
    "ma_smooth_preview": (("transform", "joint", "mesh", "skinCluster", "blendShape", "animCurve"), ()),
    # Bug, fixed 2026-12-23: what a constraint takes along and a surface that stands still lays, as a
    # car's wheels on the ground, was laid in one step; Maya lays it axis after axis: up to 2.8 cm off.
    "ma_laid": (("Constraint", "pairBlend", "animCurve", "transform", "joint", "mesh"), ()),
    # Bugs, fixed 2026-12-25: beneath a group sized unevenly and turned, an aim of any kind, and a turn
    # copied by a joint that sets its parent's size aside, were worked out in the world, which leans
    # there: up to 107 degrees off, so baked, and what hung on them with them.
    "ma_lean": (("Constraint", "animCurve", "transform", "joint"), ()),
    # Bug, fixed 2026-12-25: a follicle gives its node's own channels, in what that hangs in: under a
    # group, one sized the same along every axis too, it was baked. And one on a skinned mesh under a
    # group, a bone of the armature that bends it, was in a loop: that mesh waited for every bone.
    "ma_hung_follicles": (("follicle", "animCurve", "transform", "joint", "mesh", "skinCluster"), ()),
    # Bugs, fixed 2026-12-26: a motion path gives its node's own channels too, so one whose node, or whose
    # curve, hangs under a sized, a turned or a mirrored group came baked, keys and all.
    "ma_hung_paths": (("motionPath", "animCurve", "transform", "joint", "nurbsCurve", "mesh"), ()),
    # Bugs, fixed 2026-12-26: so did a scale constraint whose node or goal hangs under an uneven or a
    # mirrored one: Maya parts the size of each parent from what hangs there; no length in the world is that.
    # Bug, fixed 2026-12-26: a driver that reads what a constraint holds at the top of a file read its
    # place in the world, which came home as a matrix taken apart.
    "ma_read_tops": (("Constraint", "pairBlend", "animCurve", "transform", "-decomposeMatrix"), ()),
    "ma_hung_sizes": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-26: a cluster counts from where its curve stood as it was bound. One whose curve has
    # gone since, a rig grouped or mirrored after it was made, came baked with all that runs on it.
    "ma_hung_splines": (("ikHandle", "cluster", "motionPath", "animCurve", "transform", "joint", "nurbsCurve"), ()),
    # Bug, fixed 2026-12-28: what a person holds a spline's handle by (a point, parent or orient constraint) moves it
    # nowhere in Maya, whose solver stands it at its chain's end: held by both, or keyed, it came with its chain baked.
    # Bug, fixed 2026-12-29: the keys a person set on one were deleted as it landed, and came home as none.
    "ma_held_handles": (("ikHandle", "Constraint", "cluster", "transform", "joint", "nurbsCurve", "locator", "animCurve"), ()),
    # Bugs, fixed 2026-12-26: a spline chain Blender's own Spline IK cannot match came baked: one that
    # hangs, or whose curve does, alone under an uneven group, one that starts off its curve, one longer
    # than it. So did one whose first joint hangs in a joint it is not of, for how that one stands, and
    # one that twists and stretches whose joints are read by constraints held off them a little (hose).
    "ma_leaning_places": (("decomposeMatrix", "transform", "joint", "animCurve"), ()),
    "ma_splines_apart": (("ikHandle", "ikEffector", "cluster", "skinCluster", "animCurve", "transform", "joint", "nurbsCurve", "parentConstraint", "locator"), ()),
    # Bugs, fixed 2026-12-24: what drives a blend shape's weight (a wire, a driven key, math, another
    # weight, over one mesh or two) came baked, and came home as keys; a target with in-betweens was
    # several keys of a share each; and how much of its targets a blend shape gives (its envelope,
    # the weight of a group of them) was left out, unsaid. (A combinationShape comes home as math.)
    "ma_driven_shapes": (("blendShape", "skinCluster", "joint", "transform", "locator", "mesh", "animCurveUU", "animCurveTA"), ()),
    # Bug, fixed 2026-12-26: what a normal or a tangent constraint turns came baked: each is an aim
    # along how a mesh faces or a curve runs where it comes nearest, under any parent, by each way of
    # up, from several shapes, on shapes that bend, and of what is laid on the shape it is turned by.
    "ma_normals": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    "ma_normals_bent": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    "ma_tangents": (("Constraint", "animCurve", "transform", "joint", "nurbsCurve"), ()),
    "ma_aims_laid": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    "ma_aims_on_shapes": (("Constraint", "animCurve", "pairBlend", "transform", "mesh"), ()),
    # Bug, fixed 2026-12-28: an aim came baked where it points along its up, or straight back with none: the
    # shortest turn, about the axis Maya takes. In a single frame of a move it was turned about another.
    "ma_aims_back": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-28: so did one something else than its targets' own keys takes there (its weights, a
    # matrix, a solve, what it hangs in), built as if it never came there and wrong in that frame.
    "ma_aims_led": (("Constraint", "animCurve", "transform", "joint", "mesh", "ikHandle", "composeMatrix", "multMatrix"), ()),
    # Bug, fixed 2026-12-31: an aim whose target comes to stand on the very node it turns was read as going back to its
    # rest there; Maya turns it by its offset alone. It was up to half a turn off meanwhile, unsaid, or came baked.
    "ma_aims_nowhere": (("Constraint", "animCurve", "transform", "joint", "mesh", "locator"), ()),
    # Bug, fixed 2026-12-28: one of a node with a rotate axis was turned there, and wherever a size leans it,
    # as if it had none.
    "ma_aims_axis": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-29: one that missed there together with what drives its node too, or reads it, was
    # baked with that: here the end joint of an IK's chain, the up of a spline IK that needs its other way
    # too, and the up of what follows a path.
    "ma_aims_told": (("Constraint", "animCurve", "transform", "joint", "mesh", "ikHandle", "motionPath", "nurbsCurve"), ()),
    # Bug, fixed 2026-12-29: one that comes there by a way its frames were not looked at for (a turn above its
    # target undone by a move) stood half a turn off in that frame, or, its weight read off a place, was baked.
    "ma_aims_hidden": (("Constraint", "animCurve", "transform", "mesh", "decomposeMatrix"), ()),
    # Bug, fixed 2026-12-27: what a geometry constraint lays on a curve came baked, with what aimed it.
    # Each kind of curve, under any parent, a joint and a pivot of its own; then what stands beside one.
    "ma_laid_curves": (("Constraint", "animCurve", "transform", "joint", "nurbsCurve", "bezierCurve"), ()),
    "ma_laid_curves_held": (("Constraint", "animCurve", "transform", "joint", "nurbsCurve", "bezierCurve", "cluster"), ()),
    # Bug, fixed 2026-12-24: what a scene's Time Editor keeps by name (its animation sources) stayed
    # behind. Here four of keys nothing plays (one a blend shape's), and one of those a locator plays.
    "ma_clips": (("timeEditorAnimSource", "animCurve", "transform", "joint", "blendShape"), ()),
    # Bug, fixed 2026-12-25: what the clips of a scene's Time Editor play stood still. Here clips that
    # give way to each other (even, at once, by a curve), play together, repeat, are cut or slowed, and
    # one track muted, over a transform, joints, a blend shape and a number; and what reads and follows it.
    # Since 2026-12-26 they come home as those clips, where they were keys.
    "ma_time_editor": (("timeEditorAnimSource", "timeEditorClip", "timeEditorTracks", "timeEditorInterpolator", "animCurve", "Constraint", "transform", "joint", "blendShape", "multiplyDivide"), ()),
    # Bug, fixed 2026-12-30: beside a joint that clips play, the keys of the rig's other joints came home as a clip
    # too, one more that nothing plays.
    "ma_clips_beside_keys": (("timeEditorAnimSource", "timeEditorClip", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-25: joints under a group sized unevenly were bones under a bone so sized, which
    # one that sets its parent's own size aside takes no skew of: 3.4 cm off, 6.9 on the next trip.
    # Under a control so sized, and with no size of their own, an IK over them came baked.
    "ma_skewed_limbs": (("joint", "ikHandle", "ikEffector", "Constraint", "animCurve"), ()),
    # An orient constraint on the end of such limbs, one of a joint that sets a stretched
    # parent's size aside. Bugs, fixed 2026-12-25: 33 degrees off, so the limb came baked.
    "ma_skewed_ankles": (("joint", "ikHandle", "ikEffector", "Constraint", "animCurve"), ()),
    # Five legs under groups sized unevenly, each under a joint. Bugs, fixed 2026-12-30: one by keys alone,
    # bound turned, was up to 6 cm off; a skin's own node went along with the leg (a mirrored one too); a
    # skin of joints both over and under the group had its joints and IK baked; so was an IK under two such
    # groups, one turned; a group sized among the leg's joints, a joint bound at such a size over one that
    # takes it, and a skeleton with no pose of its bind stood off; a geometry group came home 100 times the size.
    "ma_uneven_legs": (("joint", "ikHandle", "ikEffector", "skinCluster", "Constraint", "transform", "mesh", "animCurve"), ()),
    # Bugs, fixed 2026-12-26: a mesh bent by a lattice whose own points something moves (a cluster, of
    # weights too, a skin, a blend shape, another lattice, a delta mush, which leaves a lattice as it
    # comes, keys, a hand after any of those) arrived unbent, and went home with no lattice.
    "ma_lattice_points": (("ffd", "lattice", "baseLattice", "cluster", "clusterHandle", "blendShape", "skinCluster", "deltaMush", "joint", "transform", "mesh", "animCurve"), ()),
    # Bug, fixed 2026-12-29: what a transform is held within, or what puts that in force, that keys or a rig
    # play stood still, unsaid: up to 6 cm off. What read one came baked.
    "ma_limits_played": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    # Keys that go more than half a turn past limits that play, by keys, a wire or their switch, or a size that comes round.
    "ma_limits_far": (("animCurve", "transform", "joint", "mesh"), ()),
    # Bugs, fixed 2026-12-29: bounds of a turn that cross as they play were held to the least, for the most; one that stands
    # at a half turn as the file was saved was dropped, its keys too; of a node mirrored by its size, the other bound was keyed.
    "ma_limits_crossed": (("animCurve", "transform", "joint", "mesh"), ()),
    # Bugs, fixed 2026-12-29: ends that cross on an axis Blender's runs the other way along were held the other way round, and
    # what read one yet to be driven read it as it stood then; ends whose rig is baked were not keyed, or let a curve go.
    "ma_limits_turned": (("animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-30: a limit that goes by a channel its own node's constraint sets, which no other app reads so, cost the node that
    # constraint, and what reads the limit its driver. The limit alone is keyed, named.
    "ma_limits_unbuilt": (("transform", "joint", "mesh", "Constraint"), ()),
    # On/offs, choices and whole numbers a person gave a group and a joint, keyed on slopes and read by a rig: math, a weight, an
    # expression, a condition, a driven key. Bug, fixed 2026-12-30: Blender holds a switch or a choice from key to key, so all that read one was baked.
    "ma_switches_on_slopes": (("animCurve", "transform", "joint", "mesh"), ()),
    # Lights, locators and pole vector constraints a person named, beside those that Maya did.
    "ma_shape_names": (("pointLight", "spotLight", "directionalLight", "locator", "poleVectorConstraint", "ikHandle", "joint"), ()),
    # Constraints that turn past half a turn, mixed with keys and let go to a rest, on joints and objects that hang under nothing: a rest
    # is told in the world, where an offset is in the armature.
    "ma_rests_at_top": (("Constraint", "pairBlend", "animCurve", "transform", "joint", "mesh"), ()),
    # Lights at sizes of their own, under one and at 1, whose size keys, an animation layer or a rig give, within limits that stand and
    # that play. Bugs, fixed 2026-12-30: a light's object, brought to size 1, kept the limits of the file's size, which held nothing here
    # and another size at home; its layers were gone; and what a rig gave it was keyed a hundredth of its size.
    "ma_light_sizes": (("transform", "mesh", "pointLight", "spotLight", "areaLight", "directionalLight", "animLayer"), ()),
    # A limit that a rig plays, on what a constraint turns: an object, and joints with an orient and without. Bugs, fixed 2026-12-30: a bone was
    # held to a size of 1 where its armature stands at another, so none of a joint's was live; its limit read the turn in another order
    # than the joint's, 1 cm off, unsaid; and came home standing still. One past its limits by another spelling of its turn is baked, named.
    "ma_limits_over_turns": (("transform", "joint", "mesh", "Constraint"), ()),
    # Bug, fixed 2026-12-30: beneath an uneven size, a joint's turn that a constraint gives had the limits of its place refused, 2.6 cm off.
    "ma_limits_over_slants": (("animCurve", "transform", "joint", "mesh", "Constraint"), ()),
    # Bug, fixed 2026-12-30: limits of a mirrored node's size that play through none, or past each other, were held otherwise, unsaid.
    # No limit of Blender's holds those of two so: they go past them there, named (``test_limit_trip``).
    "ma_limits_mirrored": (("animCurve", "transform", "mesh"), ("m_cross", "m_keyed")),
    # Bug, fixed 2026-12-30: a limit whose most plays, over a size a rig opens from none, came home as a network that works it out.
    "ma_limits_from_nothing": (("animCurve", "transform", "joint", "mesh", "-multiplyDivide", "-decomposeMatrix"), ()),
    # Bug, fixed 2026-12-29: the keys of a limit were laid on the last of the file's takes: beside any muted keys it stood still.
    "ma_limits_waiting": (("animCurve", "transform", "mesh"), ()),
    # The offset of each kind of constraint, played by keys, a wire and a driven key: one space and two, beneath what
    # turns and is sized, off a joint and off what is mirrored, with a rotate axis; a control moved by hand.
    # Bug, fixed 2026-12-30: an offset was read as it stood at the save, so each came baked, or was off unsaid.
    "ma_constraint_settings": (("Constraint", "pairBlend", "animCurve"), ()),
    # What an aim goes by, played: its axis, its up and the way up, by keys, a wire and one off its straight line; with a rotate
    # axis, on joints, in part, let go, where a size leans, in a mirror, by a sheet; one read by something else.
    "ma_constraint_ways": (("Constraint", "pairBlend", "animCurve", "joint", "mesh"), ()),
    # Each setting that plays, moving its node a little, or between the frames compared: live, or where no other app holds it
    # refused by its name, and baked. Bug, fixed 2026-12-30: each was up to 3 cm off at the frames between, with no word.
    "ma_constraint_settings_left": (("Constraint", "ikHandle", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-29: a limit of a joint that a rig turns back onto its own axes was keyed and driven about the old ones,
    # and what set or read one was refused: 31 degrees off.
    "ma_limits_back": (("Constraint", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-29: a constraint's own number (a weight, how much of it a node takes) that is
    # still or keyed, read by anything else, was a second copy of it, or none: what read it came baked.
    "ma_numbers_read": (("Constraint", "animCurve", "transform", "joint", "mesh", "ikHandle"), ()),
    # Bug, fixed 2026-12-29: how far along its path one runs, how it rolls, what an IK twists by and where on
    # a curve a point is, read by something else: a car behind another came baked.
    "ma_dials_read": (("motionPath", "animCurve", "transform", "joint", "mesh", "ikHandle", "pointOnCurveInfo"), ()),
    # Bugs, fixed 2026-12-29: a number wired straight to another of the very node that has it (a second weight
    # to the first, a share of a turn to that of a place, a roll to how far along a path) came baked, or a
    # copy of its keys, as did a turn's limit both ends of which keys switch, and a node's own place by its
    # limit where a scene of another app called that by a quote, or by a name too long for a second one.
    "ma_own_reads": (("Constraint", "pairBlend", "motionPath", "animCurve", "transform", "joint", "mesh"), ()),
    # Bug, fixed 2026-12-29: a share of its own for a turn, or for one axis, read by something else: the constraint came baked.
    "ma_axes_read": (("Constraint", "animCurve", "transform", "mesh"), ()),
    # Bug, fixed 2026-12-29: one constraint's weight that is another's of the very node, by math or a wire: of
    # those that landed the way home lost both, or gave the one's keys to the other.
    "ma_weights_between": (("Constraint", "animCurve", "transform", "mesh"), ()),
    # Bug, fixed 2026-12-29: a limit that goes by a channel of the very node it limits, by keys, a driver, math, of
    # a turn, of a joint, was no more than a number in one app and a frame late in the other, and its wire went.
    "ma_limits_inward": (("animCurve", "transform", "joint", "mesh"), ()),
    # An IK's pole worked out by a cross product.
    "ma_driven_pole": (("joint", "ikHandle", "animCurve"), ()),
    # Bugs, fixed 2026-12-27: an object's own fixed turn past its channels (Maya's rotate axis) left it
    # none of its angles, so a key on one came as a key on every frame of three. Every rotate order, a
    # camera, a light, mirrors and uneven sizes, a pivot, a limit, an offset parent matrix; then what an
    # expression, a connection, each constraint, a mix and a reader have of such a turn.
    "ma_rotate_axes": (("transform", "animCurve", "locator", "mesh"), ("lit_f",)),
    "ma_rotate_axes_held": (("transform", "animCurve", "locator", "Constraint"), ()),
    # Bugs, fixed 2026-12-27: what turns about a point off its origin (a camera's, a light's, a lattice's
    # own pivot, a pivot apart from the one it is sized about, one that is keyed) was keyed on every
    # frame to stand there, .04 off between, baked with any constraint on it, and 7 off where its pivot
    # played; and went home about its origin.
    "ma_own_pivots": (("transform", "animCurve", "Constraint", "lattice", "ffd"), ("k_dir", "k_are", "r_dir", "r_are")),
    "ma_two_pivots": (("transform", "animCurve", "locator", "mesh"), ("k_shear", "r_shear")),
    # Bug, fixed 2026-12-27: of the nodes that draw one mesh, only the first turned about its own pivot;
    # each other was keyed on every frame, or stood still, and went home about the first's.
    "ma_shared_pivots": (("transform", "animCurve", "Constraint", "mesh"), ("wall_kid",)),
    # Bug, fixed 2026-12-27: a root of a file up along Z, sized still about another point than it turns
    # about, came home from its second trip 3 off: how far its pivot was moved was read along other axes.
    "ma_pivots_z_up": (("transform", "animCurve", "mesh"), ()),
    # Bugs, fixed 2026-12-27: an animation layer over what a driven key, an expression, a wire or math plays
    # had its whole rig baked: places; then turns and sizes, a layer that takes the place of a part, one
    # whose weight is keyed, one muted; joints; one node both constrained and driven, a channel others
    # read, a child under one, in a file that stands up on Z; and every mirror and rotate order, where
    # a layer over what a constraint turns came baked too.
    "ma_layers_over_places": (("transform", "animLayer", "animBlendNode", "animCurve", "mesh"), ()),
    "ma_layers_over_turns": (("transform", "animLayer", "animBlendNode", "animCurve", "mesh"), ()),
    # Bug, fixed 2026-12-30: what layers play of a light, each kind, was its one curve from there on, unsaid.
    "ma_layers_over_lights": (("transform", "animLayer", "animBlendNode", "animCurve", "pointLight", "spotLight", "directionalLight", "areaLight"), ()),
    "ma_layers_over_joints": (("transform", "joint", "animLayer", "animBlendNode", "animCurve"), ()),
    "ma_layers_over_mixes": (("transform", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ()),
    "ma_layers_over_mixed": (("transform", "animLayer", "animBlendNode", "animCurve", "pairBlend", "motionPath", "Constraint", "mesh"), ()),
    "ma_layers_over_mirrors": (("transform", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ()),
    # Bug, fixed 2026-12-27: a layer over one axis of a channel a matrix or math is wired into whole was
    # lost, and what is wired played there, 3 off, with no word of it; one over a matrix's own number had
    # that axis keyed on every frame.
    "ma_layers_over_networks": (("transform", "animLayer", "animBlendNode", "animCurve", "decomposeMatrix", "multiplyDivide", "pointOnCurveInfo", "nurbsCurve", "mesh"), ()),
    # Bug, fixed 2026-12-27: under a layer, an aim that faces straight back had its angles in the other
    # spelling of its turn, which a layer adds to: another turn. And each home said the layers of the
    # hidden empties its aims stand on could not go to Maya, where the nodes' own did.
    "ma_layers_over_aims": (("transform", "joint", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ()),
    # Bug, fixed 2026-12-29: an aim mixed with keys under an uneven parent, a layer over it: the Empty that
    # stands in for the node plays its action and has not its dial, and the save raised and wrote no file.
    "ma_aim_layered_uneven": (("transform", "animLayer", "animBlendNode", "animCurve", "Constraint", "pairBlend"), ()),
    # Bug, fixed 2026-12-28: a layer whose own angles go past what their turn tells, over a driven key or a
    # constraint, had what it plays over baked.
    "ma_layers_over_far": (("transform", "joint", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ()),
    # Bug, fixed 2026-12-28: a layer over what rides a path or a mesh, or the pairBlend a key on it makes,
    # was no part of the ride's record: each landed as a key on every frame, or not mixed at all.
    "ma_layers_over_rides": (("transform", "joint", "animLayer", "animBlendNode", "animCurve", "motionPath", "follicle", "Constraint", "mesh"), ()),
    "ma_rides_mixed": (("transform", "joint", "pairBlend", "animCurve", "motionPath", "follicle", "Constraint", "mesh"), ()),
    # Bug, fixed 2026-12-29: what rides a mesh or a path and is mirrored by a size of its own (a node put
    # under a mirrored group is given one) stood half a turn round, and came baked, what reads its turn too.
    "ma_rides_mirrored": (("transform", "joint", "pairBlend", "animCurve", "motionPath", "follicle", "Constraint", "mesh"), ()),
    # One on several meshes, or that its weights let go of, mixed with keys or beneath layers. Added 2026-12-29.
    "ma_rivets_shares": (("transform", "joint", "locator", "pairBlend", "animLayer", "animBlendNode", "animCurve", "pointOnPolyConstraint", "mesh"), ()),
    "ma_driven_beside": (("transform", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ()),
    # Bug, fixed 2026-12-29: Blender's Limit Rotation reads the angles nearest none, so a limited turn keyed past
    # half a turn, or whose middle axis passes a quarter, stood at the limit's other side, as a size that comes round did.
    "ma_limits_round": (("transform", "joint", "locator", "animCurve", "Constraint", "-animCurveUU"), ()),
    # Bugs, fixed 2026-12-29: what held a curve stayed where the limit then had to go, a curve that leaves its limits
    # after its last key alone was not held, a mirrored node's turn went through Blender's limit, a limit of one side
    # below none took the turn's with it, and one of half a turn was read as none.
    "ma_limits_past": (("transform", "locator", "animCurve", "unitConversion", "-animCurveUU"), ()),
    # Bugs, fixed 2026-12-29: a limit under animation layers held nothing, or the other side, and no layer of a channel
    # held came home; an expression beside keys past a limit had those come home cut off, a key a frame; a layer on
    # another channel tore one that turns the node; a size of none stayed none under a least; and one that dips
    # below none between its keys had keys added on five channels. (Two ends that cross: Maya's parallel evaluation holds the most.)
    "ma_limits_beside": (("transform", "locator", "animCurve", "animLayer", "animBlendNode", "expression"), ()),
    # Bug, fixed 2026-12-29: what turns about one axis of the scene stands on the edge between the two sets
    # of angles that spell its turn, where a driver's noise took the other on single frames: mixed with
    # keys, up to 180 degrees off there.
    "ma_mixed_edges": (("transform", "pairBlend", "animCurve", "motionPath", "follicle", "Constraint", "mesh"), ()),
    # A share past none and past all: a constraint and a path over keys (by a number, keys and a plug), a
    # driver beneath a layer, and a layer whose own keys take it there. Maya goes straight on; an
    # influence of Blender's stayed at all of it, and it went home so.
    "ma_shares_past": (("transform", "joint", "pairBlend", "animBlendNode", "animCurve", "motionPath", "Constraint", "mesh"), ()),
    # How much of each channel is taken, each by a share of its own: a constraint and a path keyed, or under a
    # layer, on some axes alone, a place and a turn mixed by two attributes. All were one share (two
    # that held one number were made one for good), or baked.
    "ma_shares_apart": (("transform", "joint", "pairBlend", "animBlendNode", "animCurve", "motionPath", "Constraint", "mesh"), ()),
    # What rides a mesh or a path and holds some axes alone, keyed, under a layer or at a number: an
    # axis keyed beside a follicle's wire of all three dropped the whole scene's rig.
    "ma_rides_beside": (("transform", "mesh", "follicle", "motionPath", "pointOnPolyConstraint", "animBlendNode", "animCurve"), ()),
    # The same, those axes driven, and an aim that leaves one to a wire: by hand, that angle was
    # read one evaluation late.
    "ma_rides_driven": (("transform", "mesh", "follicle", "motionPath", "aimConstraint", "animCurve"), ()),
    # Bug, fixed 2026-12-29: a turn exactly half round about one axis, mixed with keys, stood 180 degrees
    # off in four orders of six, live and with no word of it: which way it is told goes by the last digit
    # of Maya's own math, and is now the file's to say. Two of it are told one way and then the other.
    "ma_half_turns": (("transform", "pairBlend", "animCurve", "Constraint"), ()),
    # Bugs, fixed 2026-12-29: an angle read through an orient constraint of what two targets turn failed the
    # rig; layers over some channels of a constraint came home as keys where the node holds a shear; and two
    # turns a pairBlend mixes the shortest way, in another order than the node's, came home another pose.
    "ma_read_through": (("transform", "pairBlend", "animLayer", "animBlendNode", "animCurve", "Constraint", "mesh"), ("one_way", "all_ways")),
    # NURBS surfaces that are bent, and what rides them: a skinned ribbon with follicles on it whose joints
    # bend a mesh, one that comes round, and one a lattice bends whose points only its history says. They
    # were left out, and each follicle stood still at its place. Added 2026-12-29.
    "ma_nurbs_ribbon": (("transform", "joint", "nurbsSurface", "follicle", "skinCluster", "blendShape", "cluster", "ffd", "animCurve", "mesh"), ()),
    # And still ones, which are Blender's own: open, closed and coming round, of degree 1 to 3, one of uneven
    # knots, one of points that pull unevenly, under a mirrored group, shown twice, two on one node.
    "ma_nurbs_still": (("transform", "nurbsSurface", "animCurve"), ()),
    # The other ways a surface is bent: a blend shape whose target still stands beside it and a wire, a bend,
    # keys on points nothing else moves, a cluster that takes some in part. Something rides each but the first.
    "ma_nurbs_bent": (("transform", "nurbsSurface", "nurbsCurve", "follicle", "blendShape", "wire", "nonLinear", "deformBend", "cluster", "animCurve"), ()),
    # What goes by where a surface comes nearest, and a pin on one: a foot laid on a ground that swells and
    # stood up by it, a wheel along a still one, what faces a tube that is mirrored, a pin in either space.
    "ma_nurbs_laid": (("transform", "nurbsSurface", "geometryConstraint", "normalConstraint", "pointConstraint", "uvPin", "multMatrix", "cluster", "nonLinear", "animCurve"), ()),
    # The ribbon most rigs have: a strip shaped first by three of its like that twist, wave and go by a wire
    # apart from it, then skinned; and a tube that goes to its like as that stands in the world.
    "ma_nurbs_flexi": (("transform", "joint", "nurbsSurface", "nurbsCurve", "follicle", "skinCluster", "blendShape", "nonLinear", "deformTwist", "deformSine", "wire", "cluster", "animCurve"), ()),
    # Tubes that come round on fewer points than Blender's own take, or on fewer than they have knots; points
    # moved by hand over what bends them; a bent one shown twice; three on one node, each in its own color.
    "ma_nurbs_ways": (("transform", "nurbsSurface", "follicle", "cluster", "geometryConstraint", "lambert", "animCurve"), ()),
    # Bugs, fixed 2026-12-29: of a way that comes round on fewer spans than its degree Maya leaves some points
    # where they were, up to 1.8 cm; a curve on no more points than its degree stood still under a cluster and
    # came home without it; a cluster on two points of four came home on all, a target of a loop doubled.
    "ma_nurbs_few": (("transform", "joint", "nurbsSurface", "nurbsCurve", "follicle", "motionPath", "skinCluster", "blendShape", "cluster", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: a curve that comes round on uneven knots, or under a skin, stood still, and one of
    # the fifth degree, up to 1.7 cm; one whose points pull unevenly was drawn by even ones, 0.3 cm off; one of
    # the fourth degree came home without its cluster. Each is ridden.
    "ma_curve_knots": (("transform", "joint", "nurbsCurve", "motionPath", "skinCluster", "cluster", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a node a parent constraint holds that the file opens at a size of nothing, along an
    # axis or all three, was turned up to 2.5 cm off once it grew, unsaid, and came home so or as keys.
    "ma_opens_sizeless": (("transform", "mesh", "locator", "parentConstraint", "animCurve"), ()),
    # Bug, fixed 2026-12-30: rigs that pop in out of next to nothing (1e-5, 0.001), and not out of 0, were measured there:
    # an IK, a part held off what holds it and an aim came baked, the aim called a loop.
    "ma_pops_in_tiny": (("transform", "joint", "mesh", "locator", "Constraint", "ikHandle", "ikEffector", "animCurve"), ()),
    # What bends a surface is switched off, for good or as the scene plays (its node state), or is a soft
    # modification: sheets, some ridden, a way that comes round on few spans, and curves. Added 2026-12-29.
    "ma_nurbs_states": (("transform", "joint", "nurbsSurface", "nurbsCurve", "follicle", "skinCluster", "blendShape", "softMod", "cluster", "animCurve"), ()),
    # Bug, fixed 2026-12-29: what a driver reads of a place by a decomposeMatrix's angles, or by the quaternion
    # they make, was told the other way where that place is exactly half round: baked, each of them.
    "ma_told_halves": (("transform", "decomposeMatrix", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: what hung under a node sized 0 (still, keyed through it, driven to it; in an uneven or a
    # mirrored one) went home by the inverse of a frame that has none, sized and sheared by 5e15; a joint that sets such a
    # size aside was flat here where Maya draws it whole.
    "ma_sized_to_nothing": (("transform", "joint", "mesh", "animCurveT"), ("still", "lean")),
    # Bugs, fixed 2026-12-30: a constraint whose target hangs under a node sized 0 held its node at the wrong turn and size,
    # and a rig's limb sized to nothing for a while left the skeleton it leads baked.
    "ma_held_by_nothing": (("transform", "joint", "mesh", "animCurve", "Constraint"), ()),
    # Bug, fixed 2026-12-30: a skin saved (at frame 11) while a joint of its own, or what they hang under, was sized to nothing, or bound
    # so, landed bound where no point of it could be read, and went home bent by 1e12.
    "ma_skins_on_nothing": (("transform", "joint", "mesh", "skinCluster"), ()),
    # Bugs, fixed 2026-12-30: a real size of a hundred thousandth or less went home as 0, with a shear nobody set and what
    # hung under it freed; one of a thousandth lost the axes of what a constraint turned in it; and what a constraint leads
    # in a group that pops in grew ten thousand times a lap, as did the handle of a limb there, whose pole was lost.
    "ma_small_sizes": (("transform", "joint", "mesh", "animCurve", "Constraint", "ikHandle"), ("far", "g", "flat", "pop")),
    # Bugs, fixed 2026-12-30: a character saved while it is sized to nothing went home with its rig baked, its limb's pole
    # as far as a size of 1e-12 has it; and the limits of a turn, on what has no size then.
    "ma_saved_hidden": (("transform", "joint", "mesh", "animCurve", "Constraint", "ikHandle", "skinCluster"), ("body",)),
    # Skinned meshes that hang on what moves their joints, so Maya moves them twice: one bound where a walk stands at
    # frame 12, one by a rig that grows from nothing; something else shows at 12, so the scene is measured there.
    "ma_moved_twice_late": (("transform", "joint", "mesh", "animCurve", "skinCluster"), ("walker_skin", "grown_skin")),
    # Bug, fixed 2026-12-30: what hangs under a joint whose size opens from 0 beside a limit of that joint's own went home
    # keyed, turned and sheared at the frame of no size, and stood 1.5 cm off a lap later.
    "ma_limited_from_nothing": (("transform", "joint", "mesh", "animCurve", "Constraint"), ()),
    # Bugs, fixed 2026-12-30, of Maya's *Go to Bind Pose* at home: a joint sized -1, -1, 1 was put back at 1, 1, 1 and half
    # a turn, and its mesh tore as its keys played on; one that takes the size over it was not put back at all.
    "ma_bound_mirrored": (("transform", "joint", "skinCluster", "mesh", "animCurve"), ()),
    # Bug, fixed 2026-12-30: an IK, a spline one too, with a group between two of its joints was read from the joint after
    # the group on: those over it came keyed, unsaid, and where the group stands off its joint the leg bent centimeters wrong.
    "ma_grouped_leg": (("transform", "joint", "ikHandle", "Constraint", "skinCluster", "mesh", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a skin worn over two armatures (an uneven group stands between its joints) was torn by as
    # much as its limb is long where a rig turned the bones of the other one, there and at home.
    # Bug, fixed 2026-12-31: what an object outside a rig with no size as the scene begins holds of a control in it
    # went home with an offset of nothing, unsaid where the rig shows but briefly.
    "ma_held_by_hidden": (("Constraint", "ikHandle", "joint", "mesh", "animCurve", "transform"), ()),
    "ma_split_skeletons": (("transform", "joint", "ikHandle", "Constraint", "skinCluster", "mesh", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a curve whose points are keyed, or wired to a control or to the places of two
    # (a pole's line), arrived still, unsaid: with a history and with none, closed, one a path runs along,
    # and over a blend shape of its own.
    "ma_point_keys": (("transform", "locator", "motionPath"), ()),
    # Bug, fixed 2026-12-30: what a control's second curve holds of its own (attributes, keys, a color, the
    # switch that shows it, its name) was lost, unsaid, and what reads it came baked.
    "ma_several_curves": (("transform", "joint", "locator", "nurbsCurve", "animCurve"), ()),
    # Bug, fixed 2026-12-30: what a second curve holds took the place of an attribute of the first, or of another
    # curve, whose name spells alike: a switch wired to itself, numbers 25 off.
    "ma_curve_names": (("transform", "locator", "nurbsCurve", "animCurve"), ()),
    # Bug, fixed 2026-12-30: what a curve several controls draw beside their own was given (a rig's switch) was lost.
    "ma_shared_settings": (("transform", "locator", "nurbsCurve", "animCurve"), ()),
    # Bug, fixed 2026-12-30: worked in meters, a point wired to a control landed 198 m off, and what a control
    # does to a step of a mesh's history 99 m; in millimeters a tenth of the way.
    "ma_units_m": (("transform", "locator"), ()),
    "ma_units_mm": (("transform", "locator"), ()),
    # Bugs, fixed 2026-12-30: a joint's own curve whose points are keyed, or wired to a pole, stood still, unsaid; a
    # line to a control that a hand moves far stopped 1,000 cm from where it rests.
    "ma_joint_lines": (("transform", "joint", "locator"), ()),
    # Bug, fixed 2026-12-30: what runs along the second or third curve of a control (a path, a point), its place keyed or
    # driven, started along the first.
    "ma_curve_ways": (("transform", "joint", "locator", "nurbsCurve", "motionPath", "pointOnCurveInfo", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: something that bent one of a control's curves (keys on its points, a cluster, a blend shape)
    # moved none, unsaid where that was a blend shape; two bent by skins of their own were laid on 28 helpers. A
    # skin no person named came home named after its curve, its settings as attributes of that, and a curve that takes
    # nothing of a skinned one it hangs under was at the root a lap later. (Points that play by themselves are a blend
    # shape at home, and one cluster of two curves is two over one handle.)
    "ma_curve_bends": (("joint", "skinCluster"), ()),
    # Bug, fixed 2026-12-30: a joint a still offset parent matrix sizes was told as of a size of its own, which the
    # joints under it set aside: they stood a third too near, an IK limb's end 1.5 cm short, and at home so too.
    "ma_joints_in_a_size": (("joint", "ikHandle", "animCurve"), ()),
    # Bug, fixed 2026-12-30: several curves beside a mesh of one node, an attribute of one read by the rig: a
    # node that is but the shape of another was tagged as a control, and stayed a node of its own at home.
    "ma_curves_beside": (("transform", "joint", "mesh", "nurbsCurve", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a curve of uneven knots that a skin or a cluster moves, drawn beside a sheet or hung
    # in a group that stands still, came home as a node of its own that takes nothing of what it hangs under.
    "ma_skins_beside": (("transform", "joint", "nurbsSurface", "nurbsCurve", "follicle", "motionPath", "skinCluster", "cluster", "animCurve"), ()),
    # What of the rig contract no scene before said (``rig_words.py``), made by m3trik/tests/rig_transfer/make_cases.py,
    # which tells of each: numbers of a path, an aim, an IK, a spline IK and an offset that keys or a control play, driven
    # keys past their ends each way, skins by dual quaternions, how a mesh counts its normals, a ground walked on.
    "ma_path_dials": (("motionPath", "cluster", "animCurve", "transform"), ()),
    "ma_aim_dials": (("Constraint", "animCurve", "transform"), ()),
    "ma_ik_dials": (("ikHandle", "Constraint", "animCurve", "joint"), ()),
    "ma_spline_dials": (("ikHandle", "cluster", "ramp", "animCurve", "joint"), ()),
    "ma_held_off_dials": (("Constraint", "follicle", "animCurve", "transform"), ()),
    "ma_driven_ends": (("animCurveU", "animCurveT", "transform"), ()),
    "ma_skin_methods": (("skinCluster", "joint", "mesh", "nurbsCurve", "animCurve"), ()),
    "ma_normals_counted": (("Constraint", "mesh", "animCurve", "transform"), ()),
    "ma_walkers": (("Constraint", "mesh", "animCurve", "transform"), ()),
    "ma_spline_netted": (("ikHandle", "multMatrix", "animCurve", "joint"), ()),
    # Bug, fixed 2026-12-31: a constraint that leaves its node an angle went by how the node stood when built.
    "ma_skipped_turns": (("Constraint", "animCurve", "transform", "joint"), ()),
    "ma_sizes_untold": (("Constraint", "joint", "animCurve"), ()),
    # Bug, fixed 2026-12-30: the turn a parent constraint's offset holds by a control's number went home 57 times off.
    "ma_offsets_on_axes": (("Constraint", "animCurve", "transform"), ()),
    # A rig that is a file of its own, twice, with edits; an arm mirrored under a sized control; a car on
    # ground that is not flat; keys between the frames, in every tangent.
    "ma_referenced": (("Constraint", "ikHandle", "animLayer", "animCurve", "transform", "joint", "mesh", "skinCluster"), ()),
    "ma_mirrored_arm": (("Constraint", "ikHandle", "animCurve", "transform", "joint", "mesh", "skinCluster"), ()),
    "ma_wheels": (("Constraint", "animCurve", "transform", "locator", "mesh"), ()),
    "ma_keys_apart": (("animCurve", "transform", "mesh"), ()),
    "ma_quaternions_worked": (("animCurve", "transform", "mesh"), ()),
    "ma_layered_counts": (("animLayer", "transform", "mesh"), ()),  # what counts by whole numbers plays as one
    # Bug, fixed 2026-12-30: a hair's material, home as another kind of one, was taken for a rig that moves the hair, and baked it.
    "ma_left_behind": (("transform", "joint"), ()),
    # Bug, fixed 2026-12-30: a control, or a joint that is drawn, at the end of the bone of the joint it hangs from was
    # joined to it, and no hand could move it.
    "ma_controls_at_ends": (("transform", "joint", "nurbsCurve", "locator", "animCurve"), ()),
    # A HumanIK character, every effector of its arms and legs reaching (``test_rig_graph_character.py`` has them all).
    "humanik_limbs": (("joint", "HIK", "hik", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a spline IK with *Closest* for its up axis was turned about by the keys it was baked to,
    # and one whose bones run another way than the axis it calls forward was laid by that axis, where Maya lays the
    # bones; nothing said either. Each up by each way there is to tell it; bones back, askew and spun by a Rotate Axis.
    "ma_spline_nearer": (("transform", "joint", "nurbsCurve", "ikHandle", "cluster", "animCurve"), ()),
    "ma_spline_ups": (("transform", "joint", "nurbsCurve", "ikHandle", "cluster", "animCurve"), ()),
    "ma_spline_odd": (("transform", "joint", "nurbsCurve", "ikHandle", "cluster", "animCurve"), ()),
    # Bug, fixed 2026-12-30: an orient constraint that leaves X alone, on a node whose own X alone runs along its
    # parent's, turned it wrongly where the target turns about Y and Z both, and was baked.
    "ma_left_x_none": (("transform", "mesh", "orientConstraint", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a curve bound by *Weight Blended* stood still, and nothing said so.
    "ma_rope_blended": (("transform", "joint", "nurbsCurve", "skinCluster", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a long network of math with a driven key inside it was baked whole.
    "ma_one_curve_within": (("transform", "mesh", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a node two pair blends mix came home with an attribute it never had.
    "ma_shares_two": (("transform", "mesh", "pointConstraint", "pairBlend", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: an aim, or a run along a curve, whose up is an axis of a joint was refused on its way
    # home unless the joint's child hangs along its Y or back along its X: that axis was read in the bone's axes. So
    # was a piston in a leg, which took the leg's IK along.
    "ma_ways_of_joints": (("Constraint", "motionPath", "joint", "transform", "mesh", "nurbsCurve", "animCurve"), ()),
    "ma_ram_one": (("Constraint", "ikHandle", "joint", "transform", "mesh", "nurbsCurve", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: what a parent constraint hands over from a follicle's node, or from what runs along a
    # curve, was turned another way round: a follicle's half turn told back for Maya's forward, and the side a mix goes
    # by read off angles that stood still while a mesh or a curve turned the node.
    "ma_handed_noskin": (("Constraint", "follicle", "joint", "transform", "mesh", "nurbsCurve", "animCurve"), ()),
    "ma_handed_on": (("Constraint", "follicle", "joint", "ikHandle", "transform", "mesh", "skinCluster", "nurbsCurve", "motionPath", "decomposeMatrix", "animCurve"), ()),
    # Bugs, fixed 2026-12-30: a spline IK whose nodes are in a namespace gained a parent constraint on its handle at home
    # and was baked a lap later: what a record is called was held against how an id spells it. And one rig five times,
    # under its own names, in a namespace, in two of them nested, and with a prefix that spells an id as a namespace does:
    # a rivet, a weight, a layer and its group, a formula, each made or asked for by a name with the namespace in it.
    "ma_line_still": (("joint", "ikHandle", "ikEffector", "transform", "nurbsCurve"), ()),
    "ma_names_apart": (("Constraint", "ikHandle", "joint", "transform", "mesh", "nurbsCurve", "cluster", "animLayer", "animBlendNode", "animCurve"), ()),
    # Bug, fixed 2026-12-30: a limb pulled straight (by a stretch, or a goal past its reach) stood 0.07 off at the elbow:
    # Blender's own solver ends its search a tenth of a degree short of straight. A formula folds it now.
    **{f"ma_limb_{name}": (("Constraint", "ikHandle", "joint", "transform", "nurbsCurve", "animCurve"), ()) for name in ("held", "pulled_size", "past", "out_pulled")},
    # Bug, fixed 2026-12-30: a limb whose joint's own place makes it longer or shorter, by keys or by a number of the
    # hand's, was baked: what folds it counted each bone as long as it rests, up to 7.8 off where it was left live.
    **{f"ma_limb_{name}": (("Constraint", "ikHandle", "joint", "transform", "nurbsCurve", "animCurve"), ()) for name in ("grown", "set_long", "leaned")},  # leaned: the forearm the longer one, the upper arm back from the goal
    # And a stretch by a distance, in a file saved while it pulls: the lengths were told from those it stood at.
    "ma_limb_pulled_first": (("Constraint", "ikHandle", "joint", "transform", "animCurve", "distanceBetween", "condition", "nurbsCurve", "locator"), ()),
    # Bug, fixed 2026-12-30: a limb stretched by a distance that stands still, none of it moving as it plays, was played
    # by an expression on the way home, which no one attribute held: what slides a bone that rests turned.
    "ma_limb_still": (("Constraint", "ikHandle", "joint", "transform", "nurbsCurve"), ()),
    # Bug, fixed 2026-12-30: an attribute played past its own ends (by keys, a tangent, a wire, a driven key, a layer) was
    # held at them in Blender, 0.25 off, and what a constraint weighed by it 0.75; one called "drawn" was taken for the shape's.
    "ma_past_ends": (("Constraint", "transform", "animCurve", "animLayer", "mesh", "nurbsCurve"), ()),
    # Bugs, fixed 2026-12-30: two weights keyed as the shares of one whole, which a tangent plays past it or whose turns
    # are mixed the long way, stopped the build of their constraint; and *Shortest* took a share past all of it as all.
    "ma_weights_past": (("Constraint", "transform", "animCurve", "mesh", "nurbsCurve"), ()),
    # Whole rigs and props one built on another, from the hunt for faults: an arm of both kinds with its switch, a face, a
    # body up along Z, and layers over nodes of a referenced file.
    "ma_ikfk_arms": (("transform", "joint", "ikHandle", "Constraint", "animCurve", "skinCluster"), ()),
    "ma_face": (("transform", "joint", "follicle", "Constraint", "animCurve", "skinCluster", "blendShape"), ()),
    "ma_body_up_z": (("transform", "joint", "ikHandle", "Constraint", "motionPath", "animCurve", "skinCluster"), ()),
    "ma_layers_over_references": (("transform", "locator", "Constraint", "animLayer", "animCurve"), ()),
    "ma_matrix_in_meters": (("transform", "mesh", "animCurve"), ()),
    "ma_mirrored_limb_sized": (("transform", "joint", "ikHandle", "Constraint", "animCurve", "skinCluster"), ()),
    "ma_mirrored_prop": (("transform", "joint", "mesh", "animCurve"), ()),
    "ma_orders_uncompensated": (("transform", "joint", "Constraint", "animCurve", "skinCluster"), ()),
    "ma_prop_blend_parent": (("transform", "Constraint", "pairBlend", "animCurve"), ()),
    # Keys between the frames, at a rate that is no whole number.
    "ma_keys_between": (("transform", "mesh", "animCurve"), ()),
    # The turn a constraint gives, each axis of it by a share of its own: still, keyed, a number's; sizes given along two axes of three.
    "ma_turn_shares": (("Constraint", "pairBlend", "animCurve", "transform", "mesh"), ()),
    # A tangent a studio's script may give, a seam of a UV map cut and not moved apart, a curve's points moved over what bends them: told.
    "ma_left_unsaid": (("mesh", "nurbsCurve", "skinCluster", "joint", "animCurve"), ()),
}

#: What the mapping page's known issues say of a scene: ``(the names that arrive baked, how many
#: nodes of a kind stay behind with them, how near the rest stands and a unit axis of it points
#: there, and how near it stands at home)``. (Its size is held as its turn: an uneven one goes by it.)
#: An up control read as *Relative* is one; Blender's Spline IK walks its curve by straight steps,
#: a chain's last joint 0.003 cm short in these; its IK bends a chain every joint of which keeps all
#: its axes; and Maya's search stops short of each bend of a chain, which one folded deep adds up. A network whose
#: expression is too long for a driver. A group with several parents is a group at each, with its
#: keys, and what reads its second place is baked. So is a constraint taken in part, or under a
#: layer, whose parent is sized unevenly, and an aim with no up that lets go. A
#: rotate pivot keyed alone, where nothing is sized, has its scale pivot keyed with it.
KNOWN = {
    **{f"ma_upward_{up}": (("up7",), {"ikHandle": 1}, 4e-3, 1e-3, 2e-3) for up in "yz"},
    # a knee split over two joints, whose bend goes home as each app's own numbers have it
    "ma_uneven_legs": ((), {}, 4e-3, 1e-3, 2e-3),
    "ma_ik_axes_held": (("stiff",), {"ikHandle": 1, "ikEffector": 1, "animCurve": -3}, 2e-3, 1e-3, 2e-3),
    "ma_deep_folds": ((), {}, 0.11, 0.1, 0.11),
    # the keys of a limit that are muted stay behind, named
    "ma_limits_waiting": ((), {"animCurve": 1}, 2e-3, 1e-3, 2e-3),
    # how an aim finds up, how turns mix, a pose of rest; an offset off what is sized unevenly, and of a pole
    "ma_constraint_settings_left": (("upKinds", "mixes", "rests", "unevens", "leg"), {"Constraint": 5, "ikHandle": 1}, 2e-3, 1e-3, 2e-3),
    # past its limits by the angles Maya tells its turn by, which are not those nearest none
    "ma_limits_over_turns": (("w2j2", "ow2"), {"Constraint": 1}, 2e-3, 1e-3, 2e-3),
    # all of it but its lead is what has no like, or only Maya works out, each said (``Notices``)
    "ma_left_behind": (("left",), {"transform": 1}, 2e-3, 1e-3, 2e-3),
    "ma_layers_over_networks": ((), {"decomposeMatrix": 1}, 2e-3, 1e-3, 2e-3),  # two of one matrix
    # Maya makes a pairBlend for the place and one for the turn
    "ma_rides_mixed": ((), {"pairBlend": 2}, 2e-3, 1e-3, 2e-3),
    "ma_half_turns": (("turns3", "turns4"), {"Constraint": 2, "pairBlend": 2, "animCurve": -4}, 2e-3, 1e-3, 2e-3),
    "ma_read_through": (("loose3",), {"Constraint": 1, "pairBlend": 1, "animCurve": -2}, 2e-3, 1e-3, 2e-3),
    "ma_mixed_edges": ((), {"pairBlend": 4}, 2e-3, 1e-3, 2e-3),
    # and a layer keys take past all of it comes home as one with what plays beneath, a blend node a channel
    "ma_shares_past": ((), {"animBlendNode": -6, "animCurve": -2}, 2e-3, 1e-3, 2e-3),
    "ma_shares_apart": ((), {"pairBlend": 1, "animBlendNode": -5, "animCurve": -1}, 2e-3, 1e-3, 2e-3),
    # what a pairBlend mixes beneath a layer comes home by a blend node on each channel
    "ma_layers_over_mixed": ((), {"animBlendNode": -21, "pairBlend": 7, "animCurve": 2}, 2e-3, 1e-3, 2e-3),
    # a layer over a driver and the node's own beside it plays as one with that own
    "ma_driven_beside": ((), {"animBlendNode": 2, "animCurve": 2}, 2e-3, 1e-3, 2e-3),
    "ma_instanced_target": ((), {"animCurve": -4}, 2e-3, 1e-3, 2e-3),
    "ma_odd_reads": (("reads_1",), {"transform": -1}, 2e-3, 1e-3, 2e-3),
    "ma_layered_rigs": (
        ("size_over",), {"Constraint": 1, "animLayer": 1, "animBlendNode": -9, "pairBlend": 2}, 2e-3, 1e-3, 2e-3,
    ),
    "ma_two_pivots": ((), {"animCurve": -4}, 2e-3, 1e-3, 2e-3),
    # the turn and the size of a target Maya flattens into its parent's plane are told by what singles hold none of
    "ma_held_by_nothing": (("by_orient", "by_scale", "by_parent5"), {"Constraint": 13, "animCurve": -24}, 1e-2, 1e-3, 1e-2),
    # a skin that blends the linear way and dual quaternions, point by point, bends near to Maya's
    "ma_skin_methods": (("tube2",), {}, 2e-3, 1e-3, 2e-3),
    # what HumanIK's own solve leaves over, within what ``test_ma_humanik.py`` holds it to (0.09 cm, 0.5 degrees)
    "humanik_limbs": ((), {}, 0.08, 8.5e-3, 0.08),
}

#: What a scene holds that Blender's own constraints alone play, ``{node: their kinds}``: no node tree
#: stands in for one that is exact, as a camera's that looks straight down for a frame.
PLAIN = {"ma_aims_led": {"looks_down": ["TRACK_TO"], "ahead": ["TRACK_TO"], "swung": ["TRACK_TO"], "upheld": ["TRACK_TO", "LOCKED_TRACK"]}, "ma_aims_hidden": {"beneath": ["TRACK_TO"]}}

#: What a case not of :data:`KNOWN` is held to: nothing of it an issue, no kind fewer, and how near it stands.
PLAYS = ((), {}, 2e-3, 1e-3, 2e-3)

#: The scenes held to what each node's own channels say, and to how many keys: where one is sized so near to
#: nothing that no place in the world tells.
AS_SET = {"ma_small_sizes", "ma_saved_hidden", "ma_limited_from_nothing"}

FIXTURES = Path(ROOT, "pythontk", "tests", "fixtures")
lines = []


def keep(source, name):
    """The file *source* left as *name* for real Maya to open, where a folder is named for it."""
    if os.environ.get("MAYA_SCENE_HOMES"):
        shutil.copyfile(source, os.path.join(os.environ["MAYA_SCENE_HOMES"], name))


def say(line):
    """One check, said as it is made: a run cut short then shows how far it came."""
    lines.append(line)
    print(line, flush=True)


def check(name, cond, detail=""):
    say(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_maya_scene_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.anim_utils.key_stash._key_stash import KeyStash
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.core_utils.units import Units
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils._stand_ins import StandIns
    from mathutils import Matrix, Vector
    from mathutils.kdtree import KDTree

    worst = ptk.RigVerify.worst
    UP = np.array([[100.0, 0, 0, 0], [0, 0, 100.0, 0], [0, -100.0, 0, 0], [0, 0, 0, 1]])  # Blender's world as Maya's
    TURN = UP[:3, :3].T / 100.0  # a row of a world that stands up on Z, in one that does on Y
    baked, edits, inner = [], [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        baked.extend((said or {}).get("baked") or [])
        edits.extend((said or {}).get("edits") or [])
        return said

    ptk.RigTransfer.apply = classmethod(told)
    words, read = set(), ptk.MaReading.graph

    def graph(self):
        """What a scene's rig says, its words kept (:class:`RigWords`)."""
        found = read(self)
        if self not in reads:
            reads.append(self)
            words.update(RigWords.of(ptk.RigGraph.from_dict(found).records))
        return found

    reads, ptk.MaReading.graph = [], graph
    heard = []  # each line the converter says
    unsaid = []  # what a write says Maya cannot be given: bug, fixed 2026-12-23, it said so of a node it wrote

    class Heard(logging.Handler):
        def emit(self, record):
            heard.append(record.getMessage())
            if "none Maya can be given" in record.getMessage() or "no one channel of Maya's is" in record.getMessage():
                unsaid.append(record.getMessage()[:120])

    for says in (MayaBridge, MayaSceneImport, ptk.MaReading):
        says.logger.addHandler(Heard())

    def spaced(names):
        """``({each of the cases *names*: its namespace in their scene}, {that: the case})``: none for one that goes by itself."""
        spaces = {name: MaCases.space(name) if len(names) > 1 else "" for name in names}
        return spaces, {space: name for name, space in spaces.items()}

    def written(names):
        """The scene of the cases *names* as a file. One that goes by itself comes as Maya wrote it."""
        cases, source = MaCases(names), os.path.join(tmp, "whole.ma")
        if spaces[names[0]]:
            return cases.join(source)
        Path(source).write_bytes(cases.source(names[0]))
        cases.beside(names[0], tmp)
        return source

    def held(names):
        """The scene of the cases *names* as a file, what Maya plays of it, and what each case makes of a
        hand's moves."""
        cases, source = MaCases(names), written(names)
        if spaces[names[0]]:
            truth, moved = cases.plays()
        else:
            truth, by_one = cases.truth(names[0])
            moved = {names[0]: by_one}
        if ptk.MaEval(ptk.MaText.load(source)).up == "z":  # it goes home standing up on Y, as Maya does unasked
            for said in (*truth.values(), *(said for of in moved.values() for said in of.values())):
                said.update({node: turned(world) for node, world in said.items() if "." not in node})
                said.update({points: (np.reshape(at, (-1, 3)) @ TURN).ravel().tolist() for points, at in said.items() if points.endswith((".points", ".cv", ".pivots"))})
        return source, truth, moved

    marks = set()  # what a landing gives for the way home

    def marked():
        """Note what each thing of the scene that landed was given."""
        marks.update(key for block in bpy.data.user_map() for held in (block, *getattr(block, "bones", ()), *(getattr(getattr(block, "pose", None), "bones", ()))) for key in held.keys())

    strange = set()  # what of a joined scene is no case's

    def parted(found):
        """``{case: what of *found* is its own}``: a dict, or a set, by names, or by names and what is asked
        of each, less the namespace a joined scene has the case in."""
        out = {name: type(found)() for name in spaces}
        for key in found:
            space, _colon, own = (key[0] if isinstance(key, tuple) else key).rpartition("/")[2].partition(MaCases.APART if "" not in named else "\n")
            if not _colon and "" not in named:  # as the log and a record's id have it: the namespace, then an underscore
                held = max((each for each in named if space.startswith(f"{each}_")), key=len, default="")
                space, _colon, own = held, bool(held), space[len(held) + 1 :]
            case = named.get(space if _colon else "")
            if case is None:
                strange.add(str(key))
                continue
            own = (own if _colon else space, *key[1:]) if isinstance(key, tuple) else own if _colon else key
            if isinstance(found, dict):
                out[case][own] = found[key]
            else:
                out[case].add(own)
        return out

    def turned(world):
        rows = [np.array(world[at : at + 3]) @ TURN for at in range(0, len(world), 4)]
        return [n for at, row in enumerate(rows) for n in (*row, *([float(at == 3)] if at < 4 else []))]

    def cased(text):
        """``{case: its nodes}`` of *text*, Maya's own cameras aside, and what is drawn under a shape (the
        markers of a motion path): by its name, or, of a node no person named, by what it is wired to."""
        nodes, of, near = text.nodes, {}, {}
        for node in nodes.values():
            space, colon, _own = node.name.partition(MaCases.APART)
            if space in named and (colon or not space) or "" in named:
                of[node.id] = named[space if colon and space in named else ""]
        for wire in text.wires if "" not in named else ():
            for one, two in ((wire.source[-1], wire.target[-1]), (wire.target[-1], wire.source[-1])):
                near.setdefault(one, []).append(two)
        going = list(of)
        while going:
            uid = going.pop()
            for other in (*near.get(uid, ()), *nodes[uid].children, *nodes[uid].parents):
                if other not in of and not (nodes[other].default or nodes[other].shared or nodes[other].type == "animLayer"):
                    of[other] = of[uid]
                    going.append(other)
        out = {name: [] for name in spaces}
        for node in nodes.values():
            if node.id in of and node.name not in ("persp", "top", "front", "side") and not any(nodes[above].type in ("nurbsCurve", "bezierCurve") for above in node.parents):
                out[of[node.id]].append(node)
        return out

    def counted(nodes, kinds):
        """How many of *nodes* are of each of *kinds*."""
        found = Counter(node.type for node in nodes)
        return {kind: sum(n for of, n in found.items() if of.startswith(kind.lstrip("-")) or kind == "Constraint" and of.endswith(kind)) for kind in kinds}

    def called(text, nodes):
        """The names of the shapes of lights and locators, and of the pole vector constraints, of *nodes*, by type."""
        found = {}
        for node in nodes:
            if node.type in ("locator", "poleVectorConstraint") or text.is_a(node, "light"):
                found.setdefault(node.type, []).append(node.name)
        return {kind: sorted(names) for kind, names in found.items()}

    def aimed(values, node):
        """What the aim constraint *node* gives, whatever vectors say it: each axis of its node in the
        frame it aims (toward its target, up, across the two), a rotate axis counted, and where that
        up points: along the file's own up, its x and across the two, or along the axes of the object
        it turns with. An axis held up is the same axis turned over held down, so the two are told by
        the up whose first number is positive; an up that is an object's place has no other side."""
        mode, driven, math_ = int(values.number(node, "worldUpType")), values.source(node, "constraintParentInverseMatrix")[0], ptk.MaMatrix
        turn = math_.rotation(values.three(node, "offset"), int(values.number(node, "constraintRotateOrder")))
        aim, up, turn = ptk.MaRigBuilder._squared(values.three(node, "aimVector"), values.three(node, "upVector"), turn)
        across = [*aim, 0.0, *up, 0.0, *math_.cross(aim, up), 0.0, 0.0, 0.0, 0.0, 1.0]
        held = math_.product(math_.rotation(values.three(driven, "rotateAxis")), turn, math_.inverse(across))
        way = [float(v) for v in values.three(node, "worldUpVector")] if mode > 1 else [1.0 - mode, 0.0, 0.0]
        if mode == 3:
            x, y, z = way
            way = [z, x, y] if values.up == "z" else [y, x, -z]
        long = math.sqrt(sum(v * v for v in way)) or 1.0
        ahead = math.copysign(1.0, next((v for v in way if abs(v) > 1e-6 * long), 1.0))
        return [math.degrees(v * sign) for row in range(3) for v, sign in zip(held[4 * row :], (1.0, ahead, ahead))] + [v * ahead / long for v in way]

    def at_first(text, values):
        """*values* of *text* at the first frame it plays, whatever frame it was saved at: a number a curve plays is
        compared with itself then."""
        values.go(float(ptk.MaTextScene(text).playback()["min"]))
        return values

    def offsets(text):
        """``{plug: numbers}``: what each of *text*'s constraints holds its node off by, an
        angle as the matrix it turns by, for three angles spell one turn two ways, and an aim's by
        all it gives (:func:`aimed`); the frame of its own each node stands in; and whether a joint
        takes back the size of the one above."""
        scene = ptk.MaTextScene(text)
        ptk.MaStill(scene).fold()  # a frame, or an offset, that a node of still numbers gives is that number
        values, found = at_first(text, scene.values), {}
        for node in text.nodes.values():
            still = "offsetParentMatrix" not in node.sources and values.get(node, "offsetParentMatrix")
            frame = [float(v) for v in still or ptk.MaMatrix.IDENTITY]
            if text.is_a(node, "transform") and worst(abs(a - b) for a, b in zip(frame, ptk.MaMatrix.IDENTITY)) > 1e-6:
                found[f"{node.name}.offsetParentMatrix"] = frame
            if node.type == "joint":  # of nothing wired in, whatever its switch says
                found[f"{node.name}.segmentScaleCompensate"] = [float(values.source(node, "inverseScale") is not None and values.number(node, "segmentScaleCompensate"))]
            if "Constraint" in node.type:
                of = ("offset",) if node.type != "parentConstraint" else [f"target[{at}].{what}" for at in values.indices(node, "target") for what in ("targetOffsetTranslate", "targetOffsetRotate")]
                found.update({f"{node.name}.{plug}": [math.degrees(v) for v in ptk.MaMatrix.rotation(values.three(node, plug))] if "Rotate" in plug or node.type in ("aimConstraint", "orientConstraint") else values.three(node, plug) for plug in of})
            if node.type == "aimConstraint" and values.get(node, "worldUpType") != 4:  # with no up there is one axis to it
                found[f"{node.name}.offset"] = aimed(values, node)
        return found

    def posed(text):
        """``{node: its own place in each bind pose of *text* it is in, the signs of its sizes there, and whether
        it sets aside the size over it there as it does}``: what Maya's *Go to Bind Pose* puts it back by.
        Under what had no size then it has none a number tells: its axes are as many times as long."""
        values, found = ptk.MaEval(text), {}
        for pose in (node for node in text.nodes.values() if node.type == "dagPose"):
            for at in values.indices(pose, "members"):
                member = values.source(pose, f"members[{at}]")
                place = np.array(values.matrix(pose, f"xformMatrix[{at}]"))
                if member is not None and np.abs(place).max() < 1.0 / ptk.MaMatrix.LANDED:
                    _kind, said = pose.values[f"xformMatrix[{at}]"]
                    alike = member[0].type != "joint" or bool(values.get(member[0], "segmentScaleCompensate")) == (said[-1] in ptk.MaText.TRUE)
                    found.setdefault(member[0].name, []).append(np.array([*place, *(math.copysign(1.0, float(size)) for size in said[:3]), alike]))
        return found

    def channels(text, nodes, frames):
        """``({node.channel: what it holds at each of *frames*}, {node.channel: how many keys play it})`` of each
        transform and joint of *nodes*, some of *text*'s, but where a constraint has it, or how large it is: that is as far as what
        holds it is there."""
        values, says, keys = ptk.MaEval(text), {}, {}
        nodes = [node for node in nodes if node.type in ("transform", "joint")]
        for frame in frames:
            values.go(float(frame))
            for node in nodes:
                for name in ("translate", "rotate", "scale", "shear"):
                    if name in ("translate", "scale") and (fed := values.source(node, f"{name}X")) is not None and fed[0].type.endswith("Constraint"):
                        continue
                    held = values.three(node, name) if name != "rotate" else ptk.MaMatrix.rotation(values.three(node, name), int(values.number(node, "rotateOrder")))
                    says.setdefault(f"{node.name}.{name}", []).append([float(v) for v in held])
        for node in nodes:
            for plug in (*(f"{name}{axis}" for name in ("translate", "rotate", "scale") for axis in "XYZ"), "shearXY", "shearXZ", "shearYZ"):
                fed = values.source(node, plug)
                if fed is not None and fed[0].type.startswith("animCurve"):
                    keys[f"{node.name}.{plug}"] = len(values.run(fed[0], "keyTimeValue", 2))
        return says, keys

    def mirrored(text):
        """``{node: which of its three axes its own size turns over}`` of each that has one."""
        values = at_first(text, ptk.MaEval(text))
        found = {node.name: tuple(v < -1e-6 for v in values.three(node, "scale")) for node in text.nodes.values() if node.type in ("transform", "joint")}
        return {name: axes for name, axes in found.items() if any(axes)}

    def ordered(text):
        """``{node: the order it turns in}`` of each transform of *text* but a joint, which turns
        about its bone's axes; one more, the axis the file has up, whose change respells them all."""
        values = ptk.MaEval(text)
        found = {node.name: int(values.number(node, "rotateOrder")) for node in text.nodes.values() if node.type == "transform"}
        return found if ptk.MaTextScene(text).clock()["up_axis"] == "y" else {}

    def given(text):
        """``{node.attribute}`` of what a person added to each transform of *text*, less what a writer
        gives one for its next reading."""
        return {f"{node.name}.{name}" for node in text.nodes.values() if node.type in ("transform", "joint") for name in node.added if not {name, name[:-1]} & {*ptk.MaNodes.MARKS}}

    def smoothed(text):
        """``{(mesh, setting): value}`` of what each mesh of *text* is shown smooth by at frame 1, whatever frame it was saved at."""
        values = ptk.MaEval(text)
        values.go(1.0)
        drawn = [node for node in text.nodes.values() if node.type == "mesh" and not values.get(node, "intermediateObject")]
        return {(node.name, name): values.number(node, name) for node in drawn for name in (*ptk.MaSmooth.NAMES, *(name for of in ptk.MaSmooth.ALONE.values() for name in of))}

    def sources(nodes):
        """How many clips of each name *nodes* keep, whatever they hold."""
        return Counter(ptk.MaText.given(node) for node in nodes if node.type == ptk.MaClips.NODE)

    def strays(text):
        """The actions nothing in the scene plays that are no clip of *text*, which landed, nor
        the keys it parks."""
        idle, clips = [action.name for action in bpy.data.actions if action.users - action.use_fake_user < 1], sources(text.nodes.values())
        return {name for name in idle if name not in clips and not name.startswith(KeyStash.STASH_ACTION_PREFIX)}

    def clips(text):
        """``{(clip, channel): what it holds at nine frames across the clip}`` of what *text*
        keeps by name, as Maya holds it, and how it turns between its keys (``rotationInterpolation``);
        under no channel how many clips are called so."""
        values, found = ptk.MaEval(text), {(name, ""): [float(n)] for name, n in sources(text.nodes.values()).items()}
        for clip in ptk.MaClips.read(values):
            first, last = clip.span
            for row in clip.curves:
                curve = values.key_curve(row["curve"], values.fps) if isinstance(row["curve"], ptk.MaNode) else None
                way = values.number(row["curve"], "rotationInterpolation") if isinstance(row["curve"], ptk.MaNode) else 0.0
                found[clip.name, f"{row['node'].name}.{row['plug']}"] = [first, last, way, *(curve.evaluate(first + (last - first) * step / 8.0) if curve else row["curve"] for step in range(9))]
        return found

    def farthest(of, near):
        """How far the farthest point of *of* is from the nearest of *near*."""
        tree = KDTree(len(near))
        for index, point in enumerate(near):
            tree.insert(point, index)
        tree.balance()
        return max(tree.find(point)[2] for point in of)

    nets = {}  # {a node of the scene that draws a NURBS surface, or a curve: that, as the file has it}

    def net(values, held):
        """The NURBS surface, or the curve, the node *held* draws; None where it draws none."""
        kinds = {"nurbsSurface": ptk.MaNurbsSurface, "nurbsCurve": ptk.MaCurveShape}
        shapes = [held] if held.type in kinds else ptk.MaMesh.under(values, held)
        return next((kinds[shape.type].of(values, shape) for shape in shapes if shape.type in kinds), None)

    def bent(held, points):
        """*held* (:func:`net`), its points where *points* are."""
        if not isinstance(held, ptk.MaCurveShape):
            return held.bent(points)
        return ptk.MaCurveShape(held.degree, held.form, held.knots, np.reshape(points, (-1, 3)).tolist(), held.weights)

    def line(obj, graph, curve):
        """How far the farthest point of what the curve *obj* draws is from *curve*, or a place of
        that at a knot from the nearest of them."""
        places = np.array([UP[:3] @ np.append(np.array(obj.matrix_world @ vertex.co), 1.0) for vertex in obj.evaluated_get(graph).to_mesh().vertices])
        (low, high), knots = curve.domain, np.array([curve.at(knot) for knot in curve.breaks])
        steps = np.array([curve.at(float(at)) for at in np.linspace(low, high, 4001)])
        ways, away = np.diff(steps, axis=0), places[:, None] - steps[:-1]
        shares = np.clip((away * ways).sum(axis=2) / np.maximum((ways**2).sum(axis=1), 1e-30), 0.0, 1.0)
        return worst((float(np.linalg.norm(away - shares[:, :, None] * ways, axis=2).min(axis=1).max()), farthest(knots, places)))

    def along(obj, graph, net):
        """How far the farthest corner of what *obj* draws is from the place of the surface *net* it
        is, which its UV map says by how far along the two ways that is; of a curve, :func:`line`."""
        if isinstance(net, ptk.MaCurveShape):
            return line(obj, graph, net)
        geometry = obj.evaluated_get(graph).evaluated_geometry()  # held: its mesh goes with it
        mesh, world = geometry.mesh, UP @ np.array(obj.matrix_world)
        if mesh is None or not mesh.polygons or "UVMap" not in mesh.uv_layers:
            return math.inf
        corners = {(loop.vertex_index, *map(float, uv.vector)) for loop, uv in zip(mesh.loops, mesh.uv_layers["UVMap"].uv)}
        spread = np.ptp([corner[1:] for corner in corners], axis=0)
        if np.abs(spread - 1.0).max() > 1e-6:
            return math.inf  # not the whole of it
        return worst(float(np.abs(world[:3] @ [*mesh.vertices[at].co, 1.0] - net.at(net.parameter(0, u), net.parameter(1, v))[0]).max()) for at, u, v in corners)

    def played(truth, unsized, go=None):
        """How far each node stands in Blender from where Maya puts it, how far each of its axes
        from Maya's (a unit one each, a bone's being its joint's by what the bone says; an object's
        where it is an empty beneath it that turns, that one's) and from
        that axis' size, and which plugs say another number. Where a node's pivots play its object's origin, which
        holds still in it, is at one point of its own axes, among those they come by."""
        places, turns, sizes, numbers, player, turners = Counter(), Counter(), Counter(), {}, CoreUtils.frame_player(), NodeUtils.turners()
        origins, pivots = defaultdict(list), defaultdict(list)  # of a node whose pivots play, in its own axes
        for frame, said in truth.items():
            (go or (lambda frame: player(int(float(frame)), float(frame) % 1.0)))(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            bones = {
                bone.name: obj.matrix_world @ bone.matrix @ NodeUtils.joint_frame(bone.bone).inverted()
                for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones if StandIns.joint(obj, bone.name)[0] == obj
            }  # fmt: skip
            posed = {bone.name: (obj, bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones if StandIns.joint(obj, bone.name)[0] == obj}
            for name, wanted in said.items():
                node, _dot, plug = name.partition(".")
                obj, bone = bpy.data.objects.get(node), None
                if obj is None and plug:  # a number a bone holds
                    obj, bone = posed.get(node, (None, None))
                if plug == "pivots" or plug == "points" and f"{node}.smooth" in said:
                    continue  # told with its node; its cage: Blender draws the other alone
                stood = turners.get(obj, obj).matrix_world if obj else None if plug else bones.get(name)
                if stood is None:
                    places[name] = math.inf  # gone
                    continue
                if plug == "cv":
                    places[name] = worst((places[name], along(obj, graph, bent(nets[node], wanted))))
                    continue
                if plug in ("points", "smooth"):
                    mesh, world = obj.evaluated_get(graph).data, UP @ np.array(obj.matrix_world)
                    drawn, wanted = (np.array([(*vertex.co, 1.0) for vertex in mesh.vertices]) @ world.T)[:, :3], np.reshape(wanted, (-1, 3))
                    if len(drawn) != len(wanted):
                        off = math.inf
                    elif plug == "smooth":  # each app counts those between the cage's its own way
                        off = max(farthest(drawn, wanted), farthest(wanted, drawn))
                    else:
                        off = float(np.abs(drawn - wanted).max())
                    places[name] = worst((places[name], off))
                    continue
                if plug:
                    held = obj.evaluated_get(graph)
                    has = float(not obj.hide_viewport) if plug == "visibility" else float((held if bone is None else held.pose.bones[node])[plug])
                    if not abs(has - wanted[0]) <= 1e-4:
                        numbers[f"{name} at {frame}"] = (has, wanted[0])
                    continue
                if said.get(f"{name}.visibility") == [0.0]:
                    continue  # Blender works out no place for what it does not show
                got, want = UP @ np.array(stood), np.reshape(wanted[:16], (4, 4)).T
                if f"{name}.pivots" in said:
                    own = np.linalg.inv(want)
                    origins[name].append((own @ got[:, 3])[:3])
                    pivots[name].extend((own @ (*at, 1.0))[:3] for at in np.reshape(said[f"{name}.pivots"], (-1, 3)))
                else:
                    pivot = wanted[16:] or want[:3, 3]
                    places[name] = worst((places[name], float(np.abs(got[:3, 3] - pivot).max())))
                if name.startswith(unsized):
                    continue
                size, meant = (np.linalg.norm(world[:3, :3], axis=0) for world in (got, want))
                sizes[name] = worst((sizes[name], float(np.abs(size - meant).max())))
                there = meant > 1e-6  # an axis of no size points nowhere
                turns[name] = worst((turns[name], *np.abs(got[:3, :3][:, there] / size[there] - want[:3, :3][:, there] / meant[there]).ravel()))
        for name, at in origins.items():
            places[name] = worst((places[name], float(np.ptp(at, axis=0).max()), float(np.max((np.min(pivots[name], axis=0) - at[0], at[0] - np.max(pivots[name], axis=0))))))
        return places, turns, sizes, numbers

    def by_hand(moved, unsized):
        """``{case: {control: what then stands or turns otherwise than Maya has it}}``: each control of
        *moved*, by its case, put by its own location where a hand moved it in Maya, or an attribute of its
        own set to what it did, and back: one of each case at once, for none reads another. The turn of
        what is *unsized* is not looked at."""

        def hand(plug, said):
            """The object or bone *plug* is of, what sets it as *said* has it (the location that puts it
            there, or the number of its own), and what puts it back. ``None`` where it is gone."""
            name, _dot, own = plug.partition(".")
            owner = bpy.data.objects.get(name) or next((arm.pose.bones[name] for arm in bpy.data.objects if arm.type == "ARMATURE" and name in arm.pose.bones and StandIns.joint(arm, name)[0] == arm), None)
            if owner is None or plug in said:
                was = None if owner is None else owner.get(own)
                return None if was is None else (owner, *((operator.setitem, own, held) for held in (type(was)(said[plug][0]), was)))
            place, pivot = (Vector(np.linalg.solve(UP, np.array([*(at or said[name][12:15]), 1.0]))[:3]) for at in (said[name][12:15], said[name][16:19]))
            if owner == owner.id_data:
                frame = RigUtils.own_frame(owner)
            else:
                above = owner.parent.matrix @ owner.parent.bone.matrix_local.inverted() if owner.parent else Matrix()
                frame = owner.id_data.matrix_world @ above @ Matrix.Translation(owner.bone.head_local) @ RigUtils.location_axes(owner.bone).to_4x4()
            was, into = owner.location.copy(), frame.inverted()
            if (pivot - place).length > KNOWN.get(case, PLAYS)[2] * 0.01:  # it turns about a point apart, which stands off its location by as much as before
                place = frame @ was + pivot - (owner.matrix_world if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix).translation
            return owner, *((setattr, "location", held) for held in (into @ place, was))

        # Bug, fixed 2026-12-30: what nobody shows was read where it last was. Blender works that out
        # only for what is shown and follows it: here an empty that copies it.
        dead, turners = {case: {} for case in moved}, NodeUtils.turners()
        unseen = [obj for obj in map(bpy.data.objects.get, sorted({node for told in moved.values() for said in told.values() for node in said})) if obj and not obj.visible_get()]
        copies = [bpy.data.objects.new("copies", None) for _obj in unseen]
        for copy, obj in zip(copies, unseen):
            bpy.context.scene.collection.objects.link(copy)
            copy.constraints.new("COPY_TRANSFORMS").target = turners.get(obj, obj)
        for row in itertools.zip_longest(*([(case, plug, said) for plug, said in told.items()] for case, told in moved.items())):
            together, hands, at_once = [one for one in row if one], [], {}
            for case, plug, said in together:
                held = hand(plug, said)
                hands += [held] if held else []
                at_once.update(said)
            for owner, (move, *to), _back in hands:
                move(owner, *to)
                owner.id_data.update_tag()  # a number of its own tells of itself nowhere
            bpy.context.view_layer.update()
            places, turns, *_rest = map(parted, played({"moved": at_once}, unsized, lambda _frame: None))
            for case, plug, _said in together:
                _issue, _fewer, near, turn, _again = KNOWN.get(case, PLAYS)
                wrong = {**over(places[case], near), **over(turns[case], turn)}
                if wrong:
                    dead[case].setdefault(own_name(plug.partition(".")[0]), {})[plug] = wrong
            for owner, _move, (back, *to) in hands:
                back(owner, *to)
                owner.id_data.update_tag()
            bpy.context.view_layer.update()
        for copy in copies:
            bpy.data.objects.remove(copy)
        return dead

    def says(text, truth):
        """How far each node of *text* plays from where Maya put it, and each plug from its number."""
        values, off = ptk.MaEval(text), Counter()
        for frame, said in truth.items():
            values.go(float(frame))
            for name, wanted in said.items():
                node, _dot, plug = name.partition(".")
                if plug in ("smooth", "pivots"):
                    continue  # what Maya makes of its cage (:func:`smoothed`); what the node turns about, which its points show
                if not text.find(node):
                    off[name] = math.inf  # gone
                    continue
                if plug == "points":
                    held = text.find(node)[0]
                    points, world = ptk.MaDeforms.points(values, next(iter(ptk.MaMesh.under(values, held)))), values.world(held)
                    drawn = [ptk.MaMatrix.point(point, world) for point in points]
                    off[name] = worst((off[name], float(np.abs(np.subtract(drawn, np.reshape(wanted, (-1, 3)))).max())))
                    continue
                if plug == "cv":
                    held = text.find(node)[0]
                    own = net(values, held)
                    drawn = [ptk.MaMatrix.point(point, values.world(held)) for point in own.points] if own else []
                    off[name] = worst((off[name], float(np.abs(np.subtract(drawn, np.reshape(wanted, (-1, 3)))).max()) if len(drawn) * 3 == len(wanted) else math.inf))
                    continue
                has = [values.number(text.find(node)[0], plug)] if plug else values.world(text.find(node)[0])
                off[name] = worst((off[name], float(np.abs(np.subtract(has, wanted[:16])).max())))
        return off

    def drawn():
        """What of the rig's helpers has a point of a size, which Blender draws as a ball. (Bug,
        fixed 2026-12-23: each host drew one of 10 cm at the world's origin.)"""
        graph = bpy.context.evaluated_depsgraph_get()
        made = {obj.name: obj.evaluated_get(graph).evaluated_geometry() for obj in bpy.data.objects if obj.get("rig_graph") and obj.type == "MESH"}
        return [name for name, held in made.items() if held.pointcloud and any(point.radius for point in held.pointcloud.points)]

    def late():
        """Which of the rig's helpers hold a driven custom property beside another driver, which Blender may play a
        frame late (``upstream_patches.DRIVEN_APART``); and which bones a constraint of their own reads, a loop to it.
        Bugs, fixed 2026-12-30: the stand of a turn mixed by angle did, and what a twin's posing left of a size."""
        paths = {obj.name: {fc.data_path for fc in obj.animation_data.drivers} for obj in bpy.data.objects if obj.get("rig_graph") and obj.animation_data}
        found = {name: sorted(held) for name, held in paths.items() if len({path.startswith("[") for path in held}) > 1}
        for obj in (obj for obj in bpy.data.objects if obj.type == "ARMATURE" and obj.animation_data):
            for fc in obj.animation_data.drivers:
                bone, _on, what = fc.data_path.partition('"].constraints[')
                if what and any(target.id == obj and target.data_path.startswith(f'{bone}"].') for var in fc.driver.variables for target in var.targets):
                    found.setdefault(bone.partition('["')[2], []).append(fc.data_path)
        return found

    def over(off, near):
        return {name: round(by, 4) for name, by in off.items() if not by < near}

    def own_name(name):
        """*name* less its case's namespace."""
        return name.rpartition(MaCases.APART)[2]

    rest = {path.name[: -len(".ma.gz")] for path in FIXTURES.glob("ma_*.ma.gz")} - set(SCENES)
    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [*SCENES, *sorted(rest)]  # some alone: `-- ma_rivets`
    for at_all, names in enumerate(MaCases.wholes(name for name in asked if name in SCENES)):
        (spaces, named), whole = spaced(names), names[0] if len(names) == 1 else f"whole{at_all or ''}"
        within = lambda name, own: f"{spaces[name]}{MaCases.APART * bool(spaces[name])}{own}"  # noqa: E731
        sent, truth, moved = held(names)
        was = ptk.MaText.load(sent)
        keep(sent, f"{whole}.0.ma")
        told_as = {"offsets": offsets, "clips": clips, "mirrored": mirrored, "ordered": ordered, "given": given, "smoothed": smoothed, "posed": posed}
        had, homes, nodes, values = {what: parted(tell(was)) for what, tell in told_as.items()}, [], cased(was), ptk.MaEval(was)
        for name in names:
            # Bug, fixed 2026-12-23: two kinds were counted that the scene held none of.
            none = [kind for kind, n in counted(nodes[name], SCENES[name][0]).items() if bool(n) == kind.startswith("-")]
            check(f"{name}: holds each kind it is counted for", not none, none)
        drawn_by = {name.partition(".")[0] for said in truth.values() for name in said if name.endswith(".cv")}
        nets.update({node: net(values, was.find(node)[0]) for node in drawn_by})
        unsized = tuple(within(name, start) for name in names for start in SCENES[name][1]) or ("->",)
        if os.environ.get("MAYA_SCENE_HOMES"):
            issues = [within(name, start) for name in names for start in KNOWN.get(name, PLAYS)[0]]
            with open(os.path.join(os.environ["MAYA_SCENE_HOMES"], f"{whole}.json"), "w", encoding="utf-8") as plain:
                json.dump({"plays": truth, "issue": issues}, plain)
        units = ptk.MaTextScene.worked(was)
        for lap in (1, 2):
            strange.clear()
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MayaSceneImport().import_scene(sent)
            marked()
            works = tuple(own.given(said) for own, said in zip((ptk.MaTextScene.LINEAR, ptk.MaTextScene.ANGULAR), Units.said(bpy.context.scene).values()))
            left = parted(strays(was))
            places, turns, sizes, numbers = map(parted, played(truth, unsized))
            balls = parted(set(drawn()))
            slow = parted(late())
            plain = {name: {node: [con.type for con in bpy.data.objects[within(name, node)].constraints] for node in PLAIN.get(name, ())} for name in names}
            CoreUtils.frame_player()(int(float(next(iter(truth)))))
            dead, told_of = by_hand(moved, unsized), parted({node for edit in edits if "only once it is keyed" in edit for node in edit.partition(": ")[0].split(", ")})
            sent = os.path.join(tmp, f"{whole}{lap}.ma")
            if lap == 2:  # from amid its keys: a file says the same from any frame
                scene = bpy.context.scene
                scene.frame_set((scene.frame_start + scene.frame_end) // 2, subframe=0.5)
            MayaBridge().write_transfer(sent, params={"RIG_MODE": "rig"})
            keep(sent, f"{whole}.{lap}.ma")
            back = ptk.MaText.load(sent)
            stands, keyed = parted(says(back, truth)), parted({node.rpartition("/")[2] for node in baked})
            now, nodes_now = {what: parted(tell(back)) for what, tell in told_as.items()}, cased(back)
            homes.append({name: Counter(node.type for node in nodes_now[name]) for name in names})
            for name in names:
                at, (kinds, _sizes, *elsewhere), (issue, fewer, near, turn, again) = f"{name}, lap {lap}", SCENES[name], KNOWN.get(name, PLAYS)
                out = lambda told: {node: by for node, by in told.items() if not node.startswith(issue or ("->",))}  # noqa: E731, B023
                check(f"{at}: worked in the units it was", works == units, (works, units))
                check(f"{at}: no action was left that nothing plays and the file has not", not left[name], left[name])
                for node in elsewhere[0] if elsewhere else ():
                    del places[name][node]
                off, turned_off = out(places[name]), out(turns[name])
                check(f"{at}: each node stands where Maya puts its pivot, each point where Maya draws it", off and not over(off, near), over(off, near))
                check(f"{at}: turned as Maya turns it", not over(turned_off, turn), over(turned_off, turn))
                check(f"{at}: and at the size, axis by axis", not over(sizes[name], turn), over(sizes[name], turn))
                check(f"{at}: each plug says what Maya's does", not numbers[name], numbers[name])
                check(f"{at}: nothing the rig is made with is drawn", not balls[name], sorted(balls[name]))
                check(f"{at}: nothing the rig is made with may play a frame late", not slow[name], slow[name])
                check(f"{at}: Blender's own constraints play what they play exactly", plain[name] == PLAIN.get(name, {}), plain[name])
                check(f"{at}: each control moved by hand moves what Maya's does, but those said to need a key", set(dead[name]) == told_of[name], (sorted(told_of[name]), dead[name]))
                off = out(stands[name])
                check(f"{at}: home, each stands where it did, at its size", not over(off, again), over(off, again))
                check(f"{at}: and worked in the units it was", ptk.MaTextScene.worked(back) == units, (ptk.MaTextScene.worked(back), units))
                check(f"{at}: and mirrored along the axes it was", now["mirrored"][name] == had["mirrored"][name], (had["mirrored"][name], now["mirrored"][name]))
                # Bug, fixed 2026-12-27: a node with a rotate axis that a constraint turns came home in
                # Maya's own order, whatever it had been set to.
                order, kept = had["ordered"][name], now["ordered"][name]
                off = {node: (order[node], kept[node]) for node in order if kept.get(node, order[node]) != order[node]}
                check(f"{at}: and turns in the order it did", not off, off)
                keys = [node for node in keyed[name] if not node.startswith(issue or ("->",))]
                check(f"{at}: nothing was baked", not keys, keys)
                # Bug, fixed 2026-12-25: a number keyed in the math of a channel (the weight of a driven
                # key, an expression's own time) came home as an attribute of the node it moves.
                more = {what for what in now["given"][name] - had["given"][name] if not what.startswith(issue or ("->",))}  # a handle that stays behind is notes
                check(f"{at}: and no node was given an attribute", not more, more)
                lost = [line for line in unsaid if within(name, "") in line]
                check(f"{at}: nor told as what Maya cannot be given", not lost, lost[:2])
                were, home = counted(nodes[name], kinds), counted(nodes_now[name], kinds)
                check(f"{at}: home with the nodes it left with", home == {kind: n - fewer.get(kind, 0) for kind, n in were.items()}, (were, home))
                # Bug, fixed 2026-12-30: each was named for its node at home, whatever a person had called it.
                names_were, names_are = called(was, nodes[name]), called(back, nodes_now[name])
                apart = {kind: (given_as, names_are[kind]) for kind, given_as in names_were.items() if given_as != names_are.get(kind) and len(given_as) == len(names_are.get(kind, ()))}
                check(f"{at}: the shapes of lights and locators, and poles' constraints, by their names", not apart, apart)
                looks, seen = had["smoothed"][name], now["smoothed"][name]
                check(f"{at}: each mesh shown as smooth as it was", seen == looks, {what: (looks.get(what), seen.get(what)) for what in {**looks, **seen} if looks.get(what) != seen.get(what)})
                one, two = ({of: said for of, said in told["clips"][name].items() if not of[0].startswith(issue or ("->",))} for told in (had, now))
                off = {of: (one.get(of), two.get(of)) for of in {**one, **two} if of not in one or of not in two or worst(abs(a - b) for a, b in zip(one[of], two[of])) > 1e-4}
                check(f"{at}: each clip holds what it did", not off, off)
                one, two = (out(held["offsets"][name]) if values.up == "y" else {} for held in (had, now))  # else it goes home on other axes
                apart = {plug: (two.get(plug), one.get(plug)) for plug in {**two, **one} if plug not in two or plug not in one or worst(abs(a - b) for a, b in zip(two[plug], one[plug])) > 1e-3}
                check(f"{at}: each node is held off, and joint sized, by what it was", not apart, apart)
                # Bug, fixed 2026-12-30: a pose said a group stood where its bone rests, and each place as a plain matrix.
                stood, stands_in = (held["posed"][name] if values.up == "y" else {} for held in (had, now))
                apart = {node: stands_in[node] for node in stands_in if node in stood and min(np.abs(a - b).max() for a in stood[node] for b in stands_in[node]) > near}
                check(f"{at}: each joint is put back to its bind pose from what it hangs under, as it was", not apart, apart)
                if name in AS_SET:
                    frames = [frame for frame, plays in truth.items() if any(node.startswith(within(name, "")) for node in plays)]
                    (said, by), (says_now, by_now) = (channels(text, of[name], frames) for text, of in ((was, nodes), (back, nodes_now)))
                    # a size and a move by how large they are, a turn's axis and a shear by one
                    off = {of: (a, b) for of, rows in said.items() for a, b in zip(rows, says_now.get(of, [[math.inf] * 3] * len(rows))) if not worst(abs(p - q) / (max(abs(p), 1e-9 if of.endswith("scale") else 1.0) if of.rpartition(".")[2] in ("scale", "translate") else 1.0) for p, q in zip(a, b)) <= 1e-4}
                    check(f"{at}: each channel says what it was set to", not off, off)
                    more = {of: (by.get(of, 0), by_now.get(of, 0)) for of in {**by, **by_now} if by.get(of, 0) != by_now.get(of, 0)}
                    check(f"{at}: by as many keys", not more, more)
            check(f"{whole}, lap {lap}: each name is one of a case", not strange, sorted(strange)[:20])
            del baked[:], unsaid[:], edits[:]
        for name in names:
            one, two = (home[name] for home in homes)
            check(f"{name}: and with no more of any kind a lap", one == two, {kind: (one[kind], two[kind]) for kind in {**one, **two} if one[kind] != two[kind]})

    # Every other scene of the fixtures too comes home with the clips it had and no more. Bugs, fixed
    # 2026-12-24: the actions of handles a rig had replaced went home as clips; 2026-12-25: so did a
    # layer in a layer.
    for names in MaCases.wholes(sorted(rest.intersection(asked))):
        spaces, named = spaced(names)
        sent, home = written(names), os.path.join(tmp, "home.ma")
        was = ptk.MaText.load(sent)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(sent)
        marked()
        left = parted(strays(was))
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        had, now = ({name: sources(nodes) for name, nodes in cased(text).items()} for text in (was, ptk.MaText.load(home)))
        for name in names:
            check(f"{name}: no action was left that nothing plays and the file has not", not left[name], left[name])
            check(f"{name}: home with the clips it had", now[name] == had[name], (had[name], now[name]))
    if "--" not in sys.argv:
        missing, both = RigWords.unsaid(words), sorted(words.intersection((*RigWords.BLENDER, *RigWords.NEVER)))
        check("each word a rig may say is said by a scene", not missing, missing)
        check("and those a scene made in Blender alone says, or none can, by none of Maya's", not both, both)
        missing = Notices.unsaid(heard)
        check("each way a file may fall short is told of a scene", not missing, missing)
        missing = Marks.unmet("a Blender object", marks)
        check("each mark a Blender object is given is given by one of these", not missing, missing)
except Exception:
    say("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
