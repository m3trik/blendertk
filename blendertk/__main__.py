# !/usr/bin/python
# coding=utf-8
"""A Maya scene in, a Blender file out, from a command line::

    python -m blendertk scene.ma scene.blend

Runs Blender with no window (``MayaSceneImport.convert_file``); no Maya is needed for a .ma.
"""

import sys

from blendertk import MayaSceneImport

if __name__ == "__main__":
    sys.exit(MayaSceneImport.main())
