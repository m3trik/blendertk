# !/usr/bin/python
# coding=utf-8
"""A cage shown smooth: Blender's Subdivision modifier, and Maya's smooth mesh preview of the same
cage (``ptk.MaSmooth``).

The modifier stands after all that moves the cage, as the preview does. It shows Maya's own points
by one setting Blender makes otherwise, its *Limit Surface*, off: Maya shows the net of so many
levels, and the limit is up to a tenth of a cube's size inside that at one level. Maya shows an edge
that is hard on the cage soft, but by its older way, and Blender hard: a group of one node more,
*Soft Edges*, shades it as Maya does.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, Iterator, Mapping, NamedTuple, Optional, Tuple

import pythontk as ptk

from blendertk.env_utils.ma_file._settings import Settings
from blendertk.node_utils._node_groups import NodeGroup, Wiring


class Smooth(NamedTuple):
    """How an object's cage is shown smooth."""

    #: Its Subdivision modifier, and what that shows.
    modifier: Any
    how: Any
    #: The names of what only shades the smooth mesh after it: those of a person's own, which no
    #: preview has a word for, and all of them, the modifier's too.
    shades: Tuple[str, ...]
    worn: Tuple[str, ...]


class Smooths:
    """Gives an object the modifiers that show its cage as a file says, and reads them again."""

    #: The modifiers' names: Blender's own for a Subdivision, and what softens a hard edge of it.
    NAME, SOFT = "Subdivision", "Soft Edges"
    GROUP: NodeGroup
    #: The type a Subdivision's settings ride by name as (``Settings``), the attribute that holds
    #: the name a person gave one, and the one that says its cage's faces are all shaded flat, as
    #: each it cuts them into is: Maya has hard edges, and the cut faces between them smooth.
    KIND, CALLED, FLAT = "SubsurfModifier", f"{ptk.MaSmooth.LED}Name", f"{ptk.MaSmooth.LED}ShadeFlat"
    #: What of a UV map keeps its place (``ptk.MaSmooth.MAPS``) by each of Blender's rules; the
    #: first of two that say the same is the one a landing sets.
    MAPS = {
        "NONE": "everything",
        "PRESERVE_CORNERS": "corners",
        "PRESERVE_CORNERS_AND_JUNCTIONS": "corners",
        "PRESERVE_CORNERS_JUNCTIONS_AND_CONCAVE": "joints",
        "PRESERVE_BOUNDARIES": "borders",
        "SMOOTH_ALL": "nothing",
    }
    #: The modifiers that only shade the mesh they are given; and the one node of a group that does.
    SHADING, SHADES = frozenset(("WEIGHTED_NORMAL", "NORMAL_EDIT")), "GeometryNodeSetShadeSmooth"

    @staticmethod
    def _wire(make: Wiring) -> None:
        mesh = make.given["Geometry"]
        for domain in ("EDGE", "FACE"):
            mesh = make.node(Smooths.SHADES, mesh, None, True, domain=domain)
        make.give(mesh)

    # ------------------------------------------------------------------ made
    @classmethod
    def landed(cls, how: Any) -> Dict[str, Any]:
        """``{setting: value}`` of the modifier that shows what *how* (``ptk.MaSmooth``) says."""
        return {
            "levels": how.levels,
            "render_levels": how.render_levels,
            "show_viewport": how.shown,
            "show_render": how.rendered,
            "boundary_smooth": "PRESERVE_CORNERS" if how.corners else "ALL",
            "uv_smooth": next(rule for rule, keeps in cls.MAPS.items() if keeps == how.keeps),
            "use_limit_surface": False,
        }

    @classmethod
    def wear(cls, obj: Any, how: Any, said: Mapping[str, Any]) -> None:
        """Show *obj*'s cage as *how* says, its modifier set besides as the attributes *said* of its
        mesh have it (:meth:`takes`)."""
        modifier = obj.modifiers.new(str(said.get(cls.CALLED) or cls.NAME), "SUBSURF")
        for name, value in cls.landed(how).items():
            setattr(modifier, name, value)
        for name, value in said.items():
            Settings.land(modifier, name, value)
        if said.get(cls.FLAT):
            hard = obj.data.attributes.get("sharp_edge")  # each as a side of a flat face
            if hard is not None:
                obj.data.attributes.remove(hard)
            obj.data.shade_flat()
        if how.soft:
            soft = cls.GROUP.wear(obj, cls.SOFT, {})
            soft.show_viewport, soft.show_render = modifier.show_viewport, modifier.show_render

    @classmethod
    def takes(cls, notes: Mapping[str, Any]) -> Dict[str, Any]:
        """Those of a mesh's *notes* that are its modifier's (:meth:`said`)."""
        return {name: value for name, value in notes.items() if name in (cls.CALLED, cls.FLAT) or name in Settings.names(cls.KIND)}

    # ------------------------------------------------------------------ read
    @classmethod
    def of(cls, obj: Any, rendered: Collection[Any] = ()) -> Optional[Smooth]:
        """How the cage of *obj* is shown smooth: by the last Subdivision that is on, where all
        that is on after it only shades what it makes (:meth:`_shades`); by the last that is off
        where that is not so. ``None`` where nothing shows it so, and for a *Simple* one, which
        rounds nothing. *rendered*: the modifiers only a render shows, on for now."""
        worn = list(obj.modifiers) if obj.type == "MESH" else []
        ones = [at for at, held in enumerate(worn) if held.type == "SUBSURF" and held.subdivision_type == "CATMULL_CLARK"]
        on = [at for at in ones if worn[at].show_viewport][-1:]
        after = [held for held in worn[on[0] + 1 :] if held.show_viewport] if on else []
        if not on or not all(map(cls._shades, after)):
            on, after = [at for at in ones if not worn[at].show_viewport][-1:], []
        if not on:
            return None
        held = worn[on[0]]
        soft = [other for other in worn[on[0] + 1 :] if other.show_viewport == held.show_viewport and cls.GROUP.worn(other)]
        corners, keeps = held.boundary_smooth == "PRESERVE_CORNERS", cls.MAPS[held.uv_smooth]
        how = ptk.MaSmooth(held.levels, held.render_levels, held.show_viewport and held not in rendered, held.show_render, corners, keeps, bool(soft))
        shades = [other.name for other in after if other not in soft]
        return Smooth(held, how, tuple(shades), (held.name, *(other.name for other in after)))

    @classmethod
    def _shades(cls, modifier: Any) -> bool:
        """Whether *modifier* only shades the mesh it is given, whatever it is set to: its points,
        its faces and its maps go through as they come (Blender's own *Smooth by Angle*)."""
        if modifier.type != "NODES" or modifier.node_group is None:
            return modifier.type in cls.SHADING
        gives = [node.bl_idname for tree in NodeGroup.groups(modifier.node_group) for node in tree.nodes if any(out.type == "GEOMETRY" for out in node.outputs)]
        return set(gives) <= {cls.SHADES, "NodeGroupInput", "GeometryNodeGroup", "NodeReroute"}

    @classmethod
    def look(cls, obj: Any) -> Tuple[Any, ...]:
        """All the Subdivisions of *obj* are set to, to tell one that shows alike by."""
        paths = [path for path, _made in Settings.names(cls.KIND).values()]
        return tuple((held.name, *(Settings.value(held, path) for path in paths)) for held in obj.modifiers if held.type == "SUBSURF")

    @classmethod
    def is_one(cls, modifier: Any) -> bool:
        """Whether *modifier* is one of the two that show a cage smooth."""
        return modifier.type == "SUBSURF" or cls.GROUP.worn(modifier)

    @classmethod
    def said(cls, held: Smooth, rule: Any) -> Iterator[Tuple[str, Any]]:
        """``(attribute, value)`` of each setting of the modifier of *held* that a landing of what
        the file says, *rule*, leaves otherwise: they ride the mesh by name."""
        hidden, seen = ptk.MaSmooth.HIDDEN, held.how.shown
        for name, value in Settings.said(held.modifier, cls.landed(rule)):
            if name != hidden:  # one a render alone shows is on for now (:meth:`of`)
                yield name, value
        if seen != rule.shown or not rule.stands():
            yield hidden, seen
        if held.modifier.name != cls.NAME:
            yield cls.CALLED, held.modifier.name


Smooths.GROUP = NodeGroup("maya_soft_edges", [], Smooths._wire)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
