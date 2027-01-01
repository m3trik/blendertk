# !/usr/bin/python
# coding=utf-8
"""The color each control is told by, there and back (:class:`Colors`)."""

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.env_utils.ma_file._settings import Settings
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._control_colors import ControlColors


class _Told(NamedTuple):
    """One control on its way home (:meth:`Colors.state`)."""

    name: str
    held: Any  # its node of the text
    obj: Any
    bone: str
    plays: bool  # whether Maya's own settings play its color, here and there
    shapes: List[Any]  # what draws it: its shapes, or itself, a joint of none
    way: List[int]  # down to the first of them
    lines: bool  # whether Maya draws those in the color it has here
    landed: Any  # the color a landing gave it
    keeps: bool  # whether that is its own: it has another here, or nothing says that one now
    was: Any  # what the file, by all that rode back on it, draws it in
    want: Any  # what it is to be drawn in


class Colors:
    """What Maya draws a control in, as the color Blender has for one, and the other way.

    The two never say it alike: Maya by an override on the shape, on any group above, or on a layer, by an
    index or by light; Blender by a theme's color or three numbers on the bone, by light on the object. So
    neither's setting is made of the other's. Each rides by its name, as any setting only one app has, and
    what is made of it is the color alone: as Maya draws the node where it stands (``ptk.MaColors.of``), it
    lands on the bone or the object (``ControlColors``).

    But where the file says of a control no more than that color would have it say, to the digit
    (``ptk.MaColors.plain``), nothing rides, no setting and no note: the color is Blender's to say from
    there on, as one made here is. So one made here is home with no property it had not, whoever wrote the
    file. A color it cannot say again keeps Maya's: a group's, an index, digits an 8 bit color has not, white
    (which on an object is no color), and one curve's of several controls, for what one of them says is
    said of all. A material's color has a note always (``MatManifest.show_own``): it is not the file's
    to say but its shader's, and which of the two a person changed is told by nothing else.

    Whose word counts at home is told by what the landing gave (``ControlColors.keep``). A color nobody
    touched is Maya's to say, by the settings that rode back, a property a person changed here included: so
    an index stays that index, a group's color the group's. One a person gave here, or one whose group or
    layer is no more over it, is written where the file draws the node otherwise. And what Blender's color
    rides by (``colorPalette``, ``color``) is said only where the color alone would land otherwise, as a
    color of the theme, or one of its own for a selected bone.

    A mesh or a surface is seen in such a color too, and lands with it, but its material may read it (*Object
    Info*): one that rides wins there, and what a person gives one here rides, and draws nothing in Maya.
    """

    #: What Blender's own ride by, which :meth:`state` says, and no other.
    RIDES = {"Object": (ControlColors.OBJECT,), "PoseBone": ("color.palette", *(f"color.custom.{word}" for word in ("normal", "select", "active")))}
    RIDES["Bone"] = RIDES["PoseBone"]
    #: What Blender draws in such a color, by the type of the shape: what is a control's line (a locator only
    #: where it is a bone: an Empty has no color), and the rest.
    LINES, FACES = ("nurbsCurve", "bezierCurve", "locator"), ("mesh", "nurbsSurface")
    #: Those of them that say a color of Blender's own is there.
    OWN = frozenset(("color", "colorPalette", "restColorPalette"))
    #: Why one has one color at home where it has more here.
    PLAYS, SHARED = "keys or a driver of its own play it here", "one curve draws it and others, and a display layer or keys color it"

    @classmethod
    def rides(cls, held: Any) -> Tuple[str, ...]:
        """The names Blender's own color of *held*, an object, a pose bone or its bone, rides by."""
        kind = held.bl_rna.identifier
        return tuple(Settings.called(kind, path) for path in cls.RIDES.get(kind, ()))

    # ------------------------------------------------------------------ there
    @classmethod
    def land(cls, nodes: Any, objects: Mapping[int, Any], bones: Mapping[int, Tuple[Any, str]], shapes: Mapping[int, Any]) -> Dict[str, str]:
        """Have each node of *nodes* (``ptk.MaNodes``) that lines or faces draw told by the color Maya draws
        it in: of *objects*, or of *bones*, each ``{node: ..}``, *shapes* what draws the curves of a bone. A
        joint of no style too: it is told by it once it is shown. Returns ``{a node's name: what moves}`` of
        each whose color does not play as it does there."""
        colors, left = ptk.MaColors(nodes.values), {}
        for uid, node in nodes.nodes.items():
            obj, bone = bones.get(uid) or (objects.get(uid), "")
            shape = cls._drawn(node, bool(bone))
            if obj is None or shape is None:
                continue
            way = colors.text.chains(node.node.id)[node.which]
            way = way if shape is node.node else [*way, shape.id]
            seen, plays = colors.of(shape, way), colors.plays(shape, way)
            if shape.type in cls.FACES and (not cls.OWN.isdisjoint(node.node.added) or plays is None and seen is None):
                continue
            unseen = bone and nodes.bare(uid)
            reads = {name: cls._place(nodes, uid, *read, objects, bones, shapes) for name, read in plays.reads.items()} if plays is not None else {}
            if plays is not None and plays.formula and None not in reads.values() and not unseen:
                ControlColors.drive(obj, plays.formula, reads, plays.colors, bone)
                seen = ControlColors.of(obj, bone)
            elif not cls._alike(colors, ControlColors.of(obj, bone), seen, bool(bone)):
                ControlColors.set(obj, seen, bone)
            told = [*plays.lit, *(read[1] for name, read in plays.reads.items() if reads[name] is None)] if plays is not None else []
            if told and not unseen:
                left[node.name] = ", ".join(dict.fromkeys(told))
            by = colors.giver(shape, way)
            if plays is None and cls._says_all(colors, node.node, way if shape is node.node else way[:-1], obj, bone):
                cls._forget(shape, obj, bone, shapes.get(uid))
                seen = None
            ControlColors.keep(obj, seen, bone, by.name if by is not None else "")
        return left

    @classmethod
    def _says_all(cls, colors: "ptk.MaColors", node: Any, way: Sequence[int], obj: Any, bone: str) -> bool:
        """Whether the color *obj*, or its *bone*, was given is all the file says of that of *node*, at the
        place *way* leads down to: what :meth:`state` would say of it, had it been made here."""
        drawn, lines = cls._shapes(colors.text, node, bool(bone))
        here = ControlColors.of(obj, bone)
        if not lines or cls._alike(colors, here, None, bool(bone)):  # it would say nothing
            return False
        return all(colors.plain(one, here, way if one is node else [*way, one.id], ControlColors.holds(bone)) for one in drawn)

    @staticmethod
    def _forget(shape: Any, obj: Any, bone: str, drawn: Any) -> None:
        """Take off what rode of the color of *shape*, which *obj* is, or its *bone*, that *drawn* draws."""
        held, before = getattr(drawn if bone else obj, "data", None), ""
        if bone and shape.type in ("joint", "locator"):  # what a bone is itself, and what a locator says of it
            held, before = obj.pose.bones[bone], f"{ptk.RigNode.DRAWN}." if shape.type == "locator" else ""
        for plug in (*ptk.MaColors.OVERRIDE, ptk.MaColors.USED, ptk.MaColors.WIRE):
            if held is not None and f"{before}{plug}" in held.keys():
                del held[f"{before}{plug}"]

    @classmethod
    def _shapes(cls, text: "ptk.MaText", node: Any, bone: bool) -> Tuple[List[Any], bool]:
        """``(what draws the control *node*: its shapes, or itself, a joint of none; whether those are lines)``,
        which alone are drawn in the color a control has here."""
        shapes = [text.nodes[uid] for uid in node.children if text.is_a(text.nodes[uid], "shape") and not text.nodes[uid].values.get("intermediateObject")]
        # Hair is no line; and an Empty has no color, though what it is drawn by has one there.
        lines = bool(shapes) and all(shape.type in cls.LINES[: 3 if bone else 2] and not shape.values.get(ptk.MaNodes.STRAND[0]) for shape in shapes)
        if not lines:
            shapes.sort(key=lambda shape: shape.type not in cls.FACES)
        return ([node], True) if not shapes and bone and text.is_a(node, "joint") else (shapes, lines)

    @staticmethod
    def _place(nodes: Any, uid: int, at: Any, plug: str, objects: Mapping[int, Any], bones: Mapping[int, Tuple[Any, str]], shapes: Mapping[int, Any]) -> Optional[Tuple[Any, str]]:
        """Where what *plug* of the node *at* is here is held, a property of its name: of what the node
        *uid* hangs under where that is one; a display layer's on the scene (:meth:`layer_plug`)."""
        import bpy

        if at.type in nodes.values.LAYERS:
            name = Colors.layer_plug(nodes.called(at), plug)
            return (bpy.context.scene, f'["{bpy.utils.escape_identifier(name)}"]') if name in bpy.context.scene.keys() else None
        drawn, up = not nodes.scene.is_a(at, "transform"), uid
        while not drawn and up is not None and nodes.nodes[up].node is not at:
            up = nodes.nodes[up].parent
        uid = up if up is not None else nodes.of_node.get(at.id)
        obj, bone = bones.get(uid) or (objects.get(uid), "")
        held = obj
        if drawn:
            held = getattr(shapes.get(uid) if bone else obj, "data", None)
        elif bone:
            held = obj.pose.bones[bone]
        if held is None or plug not in held.keys():
            return None
        return (held, f'["{plug}"]') if drawn or not bone else (obj, f'pose.bones["{bpy.utils.escape_identifier(bone)}"]["{plug}"]')

    # ------------------------------------------------------------------ what a display layer plays
    @staticmethod
    def layer_plug(name: str, plug: str) -> str:
        """The property of the scene that holds what *plug* of the display layer *name* plays, as the
        layer, a collection here, has no keys."""
        return f"{name}.{plug}"

    @classmethod
    def layer_says(cls, values: "ptk.MaEval", layer: Any, name: str, plugs: Sequence[str]) -> Dict[str, Any]:
        """``{its property (:meth:`layer_plug`): what it is now}`` of each of *plugs* of the node *layer*."""
        return {cls.layer_plug(name, plug): list(values.three(layer, plug)) if plug == ptk.MaColors.RGB else int(values.number(layer, plug)) for plug in plugs}

    @staticmethod
    def layer_set(scene: Any, said: Mapping[str, Any]) -> None:
        """Set on *scene* what :meth:`layer_says` gives."""
        for name, value in said.items():
            scene[name] = value

    @classmethod
    def layers_held(cls, scene: Any) -> Dict[str, Tuple[Any, str]]:
        """``{a property of *scene*: (the collection a display layer is, its setting)}`` of each that holds one (:meth:`layer_plug`)."""
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        layers = NodeUtils.names_home(group for group in scene.collection.children_recursive if group.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.LAYER)
        held = {cls.layer_plug(name, plug): (group, plug) for group, name in layers.items() for plug in ptk.MaNodes.LAYER_PLAYS}
        return {name: held[name] for name in scene.keys() if name in held}

    @staticmethod
    def _alike(colors: "ptk.MaColors", here: Any, there: Any, bone: bool = True) -> bool:
        """Whether *here*, a color of Blender's, is the one Maya draws, *there*, or the nearest to that a file
        says (``ptk.MaColors.light``). An object of no color is white."""
        if colors.same(here, ControlColors.WHITE if there is None and not bone else there):
            return True
        return there is not None and here is not None and colors.same(there, colors.seen(colors.light(here)))

    @classmethod
    def _drawn(cls, node: Any, bone: bool) -> Any:
        """The shape, or the joint, whose color is that of *node* here: the first of its curves, for what
        draws several draws as that; ``None`` where Blender draws nothing of it in such a color."""
        faces = node.drawn if node.drawn is not None and node.drawn.type in cls.FACES else None
        if node.curves or not bone:
            return node.curves[0] if node.curves else faces
        return node.locator or faces or (node.node if node.is_joint else None)

    # ------------------------------------------------------------------ home
    @classmethod
    def state(cls, text: "ptk.MaText", values: "ptk.MaEval", made: Iterable[Tuple[Any, Any]]) -> Dict[str, str]:
        """Say the color of each of *made*, ``(what is stated (``Stated``), its node of *text*)`` from the top
        down: by Maya's own, on the shape its lines are, or the joint that draws itself, where the file draws
        that otherwise than a person has it here, and by Blender's name what that does not tell. Returns
        ``{its name: why}`` of each that has more colors here than there."""
        colors, left = ptk.MaColors(values), {}
        playing: Dict[Any, Dict[str, bool]] = {}
        rows: List[_Told] = []  # all told before one is written, for what one says colors others
        for node, held in made:
            if node.shown or held.id not in text.nodes:
                continue
            obj, bone = node.obj, node.name if node.bone else ""
            if obj not in playing:
                playing[obj] = ControlColors.played(obj)
            rows.append(cls._told(colors, node.name, held, obj, bone, bool(playing[obj].get(bone))))
            if bone in playing[obj] and not rows[-1].plays:
                left[node.name] = cls.PLAYS
        changed = {row.held.id for row in rows if row.lines and row.keeps and not cls._stands(colors, row, row.was)}
        apart, written = cls._part(colors, rows, changed), set()
        for row in rows:
            uid = row.held.id
            if (uid in changed or uid in apart or not written.isdisjoint(row.way)) and not cls._write(colors, row, uid in changed, apart, written):
                left[row.name] = cls.SHARED
            if not row.plays:
                cls._ride(colors, row)
        return left

    @classmethod
    def _told(cls, colors: "ptk.MaColors", name: str, held: Any, obj: Any, bone: str, plays: bool) -> _Told:
        text = colors.text
        shapes, lines = cls._shapes(text, held, bool(bone))
        way = [*text.chains(held.id)[0], *(shape.id for shape in shapes[:1] if shape is not held)]
        plays = plays and bool(shapes) and colors.plays(shapes[0], way) is not None
        was, here = colors.of(shapes[0], way) if shapes else None, ControlColors.of(obj, bone)
        landed, by = ControlColors.landed(obj, bone)
        keeps = not plays and (not cls._alike(colors, here, landed, bool(bone)) or landed is not None and bool(shapes) and not colors.says(shapes[0], way, by))
        return _Told(name, held, obj, bone, plays, shapes, way, lines, landed, keeps, was, here if keeps and lines else was)

    @classmethod
    def _stands(cls, colors: "ptk.MaColors", row: _Told, now: Any) -> bool:
        """Whether the file, which draws *row* in *now*, draws it in the color it is to have, and in no other."""
        return cls._alike(colors, row.want, now, bool(row.bone)) and colors.plays(row.shapes[0], row.way) is None

    @staticmethod
    def _part(colors: "ptk.MaColors", rows: Sequence[_Told], changed: Set[int]) -> Dict[int, Optional[Mapping[str, Any]]]:
        """``{what holds a shape that others hold too, whose colors are apart now that one is *changed*: what
        the shape said of its color, for each to say (``ptk.MaColors.free``); ``None`` where it says it still}``."""
        places: Dict[int, List[_Told]] = {}
        for row in rows:
            for shape in row.shapes if row.lines else ():
                if len(shape.parents) > 1:
                    places.setdefault(shape.id, []).append(row)
        out: Dict[int, Optional[Mapping[str, Any]]] = {}
        for uid, those in places.items():
            if any(row.held.id in changed for row in those) and not all(colors.same(those[0].want, row.want) for row in those):
                out.update(dict.fromkeys((row.held.id for row in those), colors.free(colors.text.nodes[uid])))
        return out

    @classmethod
    def _write(cls, colors: "ptk.MaColors", row: _Told, changed: bool, apart: Mapping[int, Any], written: Set[int]) -> bool:
        """Have the file draw *row* in the color it is to have, as one *changed* or as what is written over it
        would have it otherwise: on its shapes, or, *apart* from the others its shape draws, on itself.
        Whether it does."""
        uid = row.held.id
        if not row.shapes or (cls._stands(colors, row, colors.of(row.shapes[0], row.way)) if changed else colors.same(row.want, colors.of(row.shapes[0], row.way))):
            return True
        if uid not in apart:
            for shape in row.shapes:
                colors.give(shape, row.want, row.way if shape is row.shapes[0] else [*row.way[:-1], shape.id], ControlColors.holds(row.bone))
                written.add(shape.id)
            return True
        written.add(uid)
        return apart[uid] is not None and colors.give_place(row.held, row.want, None if changed else apart[uid], ControlColors.holds(row.bone))

    @classmethod
    def _ride(cls, colors: "ptk.MaColors", row: _Told) -> None:
        """Say by Blender's names the color of *row* where a landing would leave another: of one nobody touched
        what it holds beside the color it was given."""
        text, obj, bone = colors.text, row.obj, row.bone
        given = row.landed if not row.keeps else colors.of(row.shapes[0], row.way) if row.shapes else None
        if ControlColors.as_set(obj, given, bone):
            return
        for owner in (obj.pose.bones[bone], obj.data.bones[bone]) if bone else (obj,):
            names = cls.rides(owner)
            for name, value in Settings.said(owner):
                if name in names and text.long(row.held, name) is None:  # nor what a person called so
                    text.give(row.held, name, value)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
