# Maya binary scene -> the same scene as Maya's own text. Rendered by MayaSceneImport -- do not edit by hand.

"""Open a ``.mb`` in a headless Maya and save it as the ``.ma`` that Blender's side reads.

Maya writes its own file of it, its references' nodes in it, and leaves out what belongs to a
plug-in this Maya lacks, which it would refuse to write as text. Where mayatk is found it also
works out what only Maya can (``mayatk.MaSaving``); without it, the reader names each such thing.

Runs under ``mayapy``; the run is judged by its artifact, never by the exit code (a
standalone Maya can fault on its way out), so a failed one leaves none.
"""

import logging
import sys

__TOOLKITS__
import pythontk as ptk

SRC_PATH = r"__SRC_PATH__"
OUT_PATH = r"__OUT_PATH__"
PART = OUT_PATH[: -len(".ma")] + ".part.ma"


def progress(done, text):
    """A marker the parent's footer follows while Maya works."""
    print(ptk.ProgressRelay.line(done, 3, text), flush=True)


def warn(text):
    """A marked line reaches the person who pulled (``ptk.ScriptRunResult.warnings``)."""
    print(ptk.ScriptRunResult.WARNING + " " + text, flush=True)


def open_scene(cmds):
    """The scene, every reference read in. Maya raises for one that loaded with errors too."""
    try:
        cmds.file(SRC_PATH, open=True, force=True, ignoreVersion=True, loadReferenceDepth="all")
    except RuntimeError as error:
        if not cmds.ls(assemblies=True):
            raise
        print("opened with errors: {}".format(error))
    while cmds.file(query=True, reference=True):  # a reference's own come up as it goes
        cmds.file(cmds.file(query=True, reference=True)[0], importReference=True)


def drop_unknown(cmds):
    """Remove the nodes of each plug-in this Maya lacks: by mayatk's saver where it is found,
    else by Maya's own Optimize Scene Size."""
    try:
        from mayatk import MaSaving
    except ImportError:
        import maya.mel as mel

        held = cmds.ls() or []
        mel.eval('source "cleanUpScene.mel"; deleteUnknownNodes();')
        gone = [node for node in held if not cmds.objExists(node)]
        if gone:
            warn("Left out, of a plug-in this Maya does not have: {}.".format(", ".join(gone)))
        return
    for said in MaSaving.drop_unknown():
        warn(said)


def save(cmds):
    """mayatk's saver where it is found, else Maya's own save alone."""
    try:
        from mayatk import MaSaving
    except ImportError:
        cmds.file(rename=PART)
        cmds.file(save=True, type="mayaAscii", force=True)
        ptk.HandoffManifest.build(**{ptk.HandoffManifest.SOURCE: {"path": SRC_PATH}}).write(PART)
        return
    cameras = set(cmds.listRelatives([c for c in cmds.ls(cameras=True) if cmds.camera(c, query=True, startupCamera=True)], parent=True, fullPath=True) or [])
    for said in MaSaving.save([node for node in cmds.ls(assemblies=True, long=True) if node not in cameras], PART):
        warn(said)


def main():
    import maya.standalone

    progress(0, "Starting Maya")
    maya.standalone.initialize(name="python")
    import maya.cmds as cmds

    logging.basicConfig(level=logging.INFO, format="::%(levelname)s:: %(message)s", stream=sys.stdout)
    progress(1, "Opening the scene")
    open_scene(cmds)
    drop_unknown(cmds)
    progress(2, "Saving it as text")
    save(cmds)
    ptk.FileUtils.replace_file(PART, OUT_PATH)  # last: a Maya that dies part way leaves no artifact
    progress(3, "Saved")


ptk.ProcessExit.run(main)
