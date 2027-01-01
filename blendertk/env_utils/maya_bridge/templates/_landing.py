# What lands a Blender payload in Maya, for every script that does: MayaBridge.render_context
# puts this text where a template names LANDING, after the lines that let this Maya import the
# sender's mayatk and pythontk. Hidden from the panel (the underscore), never run alone.
import maya.cmds as cmds
import pythontk


def scene_import():
    """mayatk's importer. Raises ImportError where it is absent, or where it or the
    pythontk it runs on was loaded here before and is older than the sender's: an older
    one reads no ``.ma`` as a payload, or finds no document inside it."""
    from mayatk.env_utils.blender_bridge._scene_import import BlenderSceneImport

    if not (hasattr(pythontk.HandoffManifest, "SPEC") and hasattr(BlenderSceneImport, "_import_ma")):
        raise ImportError("the mayatk or pythontk here is older than the sender's: update both")
    return BlenderSceneImport


def import_payload(path, shader_type, media_home, reduce_keys=None):
    """Import the payload at *path*; return its transforms.

    Through ``mayatk.BlenderSceneImport.import_payload``, the ONE consumer every Blender
    payload goes through -- a send, a save_as and mayatk's own pull -- so each section, and
    each repair of what the importer leaves behind, lands the same way wherever a Blender
    scene enters Maya. Without mayatk the importer runs bare, and a console line says so.
    *media_home* is asked where a texture read from temp goes, each script's own answer;
    *reduce_keys* thins the keys a rig's motion was baked into (None keeps every key).
    """
    try:
        engine = scene_import()
    except Exception as error:
        print(
            "mayatk unavailable ({}); importing the payload bare: its own nodes alone, no "
            "material rebuilt as another shader and no texture copied home.".format(error)
        )
        return import_plain(path)
    return engine(log_level="WARNING").import_payload(
        path, shader_type=shader_type, media_home=media_home(), reduce_keys=reduce_keys
    )


def import_plain(path):
    """Maya's own import of the payload; return its transforms."""
    nodes = cmds.file(path, i=True, type="mayaAscii", ignoreVersion=True, returnNewNodes=True) or []
    return cmds.ls(nodes, type="transform") or []
