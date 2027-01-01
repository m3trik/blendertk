# !/usr/bin/python
# coding=utf-8
"""A bone that stands in for a joint of another armature, both ways."""

from typing import Any, Iterator, Mapping, Tuple

import numpy as np

from blendertk.rig_utils._rig_utils import RigUtils


class StandIns:
    """A bone in the armature a mesh is worn in, for each joint that moves the mesh from another.

    Blender's Armature modifier moves a mesh by one armature's bones, evens a point's weights over those
    alone, and takes what moves the armature's object out of a mesh that does not hang on it. Maya's skin
    knows joints, wherever they hang. So where the joints of a skin are the bones of several armatures
    (one ends where an uneven size skews what is under it, as no bone holds), or of one that moves against
    the mesh, the mesh is worn in the one that stands still to it, and a joint of any other is there by a
    hidden bone of its name that follows it: a *Child Of*, whose inverse is where that joint was bound. It
    carries the bone whole, a skew with it (measured: 3e-6 of a unit, both armatures moving), and what a
    joint leaned by as it was bound is in the inverse, where no rest holds it.

    A second Armature modifier is no way there: a point both weigh loses, in its part of the second, what
    moves that armature.

    Read back, such a bone is the joint it follows (:meth:`joint`), bound where its inverse says (:meth:`stood`).
    """

    #: The mark (``bone["rig_graph"]``) of such a bone: no part of the scene it was built from (``NodeSwitches.is_helper``).
    KIND = "joint"

    @classmethod
    def stand(cls, arm: Any, joints: Mapping[str, Tuple[Any, str, Any]]) -> None:
        """Have each bone of *arm* that *joints* names follow its joint, ``{bone: (the joint's armature, its
        bone, where that was bound, 4 x 4 in the space of *arm*)}``: it rests there, with that bone's length."""
        from mathutils import Matrix

        with RigUtils._active_mode(arm, "EDIT"):
            for name, (obj, joint, stood) in joints.items():
                bone, rest, axes = arm.data.edit_bones[name], np.eye(4), stood[:3, :3]
                flip = np.sign(np.linalg.det(axes))  # a bone rests on no mirrored axes
                rest[:3, :3], rest[:3, 3] = axes * flip if flip else np.eye(3), stood[:3, 3]
                bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, obj.data.bones[joint].length * float(np.linalg.norm(axes[:, 1])) or 1.0, 0.0)
                bone.matrix = Matrix(rest.tolist())
        for name, (obj, joint, stood) in joints.items():
            RigUtils.hide_bone(arm, name)
            arm.data.bones[name]["rig_graph"] = cls.KIND
            # Its owner told in POSE, a Child Of leaves out where the armature's own object stands.
            con = RigUtils.add_bone_constraint(arm, name, "CHILD_OF", target=obj, subtarget=joint, owner_space="POSE")
            con.inverse_matrix = Matrix(np.linalg.pinv(stood).tolist())

    @classmethod
    def turned(cls, arm: Any, turns: Mapping[str, Any]) -> Iterator[Tuple[Any, Any]]:
        """Each constraint by which a stand-in follows a bone of *arm* whose rest *turns* names, ``{bone: what it
        turns by, on its own axes (4 x 4)}``, with the inverse that has it stand where it did."""
        import bpy

        for other in (obj for obj in bpy.data.objects if obj.type == "ARMATURE" and obj != arm):
            for bone in other.data.bones:
                con = cls._follows(other, bone.name)
                if con is not None and con.target == arm and con.subtarget in turns:
                    yield con, turns[con.subtarget].inverted_safe() @ con.inverse_matrix

    @classmethod
    def _follows(cls, arm: Any, name: str) -> Any:
        """The constraint by which the bone *name* of *arm* follows a joint for it; ``None`` for any other
        bone, and one a person holds otherwise since."""
        held = [con for con in arm.pose.bones[name].constraints if con.enabled] if arm.data.bones[name].get("rig_graph") == cls.KIND else ()
        for con in held:
            if len(held) == 1 and con.type == "CHILD_OF" and con.influence == 1.0 and con.target is not None and con.target.type == "ARMATURE" and con.subtarget in con.target.data.bones:
                return con
        return None

    @classmethod
    def joint(cls, arm: Any, name: str) -> Tuple[Any, str]:
        """The joint, ``(its armature, its bone)``, that the bone *name* of *arm* is: the one it stands in for, or itself."""
        con = cls._follows(arm, name)
        return (arm, name) if con is None else (con.target, con.subtarget)

    @classmethod
    def stood(cls, arm: Any, name: str) -> Any:
        """Where the bone that the stand-in *name* of *arm* follows was bound, in the space of *arm* (4 x 4)."""
        return np.linalg.pinv(np.array(cls._follows(arm, name).inverse_matrix, "f8"))


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
