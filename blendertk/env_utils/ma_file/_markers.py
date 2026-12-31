# !/usr/bin/python
# coding=utf-8
"""The markers of the timeline, which are Maya's Time Slider bookmarks (``ptk.MaBookmarks``)."""

from typing import Any, Callable, Dict, Iterable, List, Mapping

import pythontk as ptk


class Markers:
    """A marker of the timeline and a bookmark of the Time Slider, each the other's.

    A bookmark lands as a marker where it starts. A marker holds no more than a name, a frame
    and a camera, so what else a bookmark says rides on the scene (:attr:`PROP`), a row by
    Maya's own words for each that says any: a marker moved since takes its stop along, and one
    renamed keeps what it had by its frame. A marker made here is a bookmark of one frame.
    """

    #: The scene's property, ``[{"name", "start", "stop", "color", "priority"}, ...]``.
    PROP = "timeSliderBookmarks"

    @classmethod
    def land(cls, scene: Any, rows: Iterable[Mapping[str, Any]], camera: Callable[[Any], Any]) -> int:
        """Make a marker on *scene* for each of *rows*, *camera* giving the object a camera node
        landed as; how many. One the scene has already, by its name and frame, is not made twice."""
        held, kept, count = {(marker.name, marker.frame) for marker in scene.timeline_markers}, cls._kept(scene), 0
        for row in rows:
            name, frame = str(row["name"]), int(round(row["start"]))
            if (name, frame) in held:
                continue
            marker, count = scene.timeline_markers.new(name, frame=frame), count + 1
            if row.get("camera") is not None:
                marker.camera = camera(row["camera"])
            said = {"start": float(row["start"]), "stop": float(row["stop"]), "color": [float(part) for part in row["color"]], "priority": int(row["priority"])}
            if said != cls._plain(frame):
                kept.append({"name": marker.name, **said})
        if count and kept:
            scene[cls.PROP] = kept
        return count

    @classmethod
    def rows(cls, scene: Any) -> List[Dict[str, Any]]:
        """The markers of *scene* as ``ptk.MaBookmarks.write`` takes them, each ``camera`` the
        object it switches to."""
        kept, out = cls._kept(scene), []
        for marker in sorted(scene.timeline_markers, key=lambda marker: (marker.frame, marker.name)):
            told = [(row["name"] != marker.name, round(row["start"]) != marker.frame, at) for at, row in enumerate(kept)]
            other, moved, at = min(told, default=(True, True, -1))
            said = cls._plain(marker.frame)
            if not (other and moved):
                said = kept.pop(at)
                by = marker.frame - round(said["start"])
                said = {**said, "start": said["start"] + by, "stop": said["stop"] + by}
            out.append({**said, "name": marker.name, "camera": marker.camera})
        return out

    @classmethod
    def _plain(cls, frame: int) -> Dict[str, Any]:
        """What a bookmark at *frame* says that a marker says as well."""
        return {"start": float(frame), "stop": float(frame), "color": list(ptk.MaBookmarks.PLAIN["color"]), "priority": ptk.MaBookmarks.PLAIN["priority"]}

    @classmethod
    def _kept(cls, scene: Any) -> List[Dict[str, Any]]:
        """The rows :attr:`PROP` holds."""
        return [{**row.to_dict(), "color": [float(part) for part in row["color"]]} for row in scene.get(cls.PROP) or ()]


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
