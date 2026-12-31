# !/usr/bin/python
# coding=utf-8
"""``pythontk.Trial`` in Blender."""

import pythontk as ptk

from blendertk.testing.trial_host import BlenderTrialHost


class Trial(ptk.Trial):
    """A tool tried over awkward Blender scenes: what it raised, changed that it was not given, left after
    one undo, or made otherwise where nothing should differ. See ``pythontk.Trial``.

    It starts new scenes, so it runs in a Blender of its own (``blender --background``,
    ``blender.python.exec``); in a person's it refuses to replace a scene that holds work. Undo makes
    every object anew, so a tool reads the ones it is handed and keeps none from an earlier run.

    Example:
        print(btk.Trial(btk.mirror, options={"axis": ["x", "-z"]}, keeps=["shape"]).run())
        names = btk.Trial.scene(shown="excluded collection", history="skin")   # an awkward scene to work in
    """

    HOST = BlenderTrialHost
