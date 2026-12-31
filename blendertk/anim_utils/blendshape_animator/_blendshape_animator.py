# !/usr/bin/python
# coding=utf-8
"""The Blendshape Animator on shape keys: :class:`BlendshapeAnimator`."""

from typing import Any, Optional

import pythontk as ptk

from blendertk.anim_utils.blendshape_animator.blendshape_host import (
    BlenderBlendshapeHost,
)


class BlendshapeAnimator(ptk.BlendshapeAnimatorBase):
    """A morph between two meshes on a shape key's value, with in-between shapes to
    sculpt: :class:`pythontk.BlendshapeAnimatorBase` over
    :class:`~.blendshape_host.BlenderBlendshapeHost`.

    mayatk's ``recover_setup`` has no counterpart: a shape key is data on its mesh, not a
    node that can break. Its lost keys are :meth:`recover_animation`'s, as there.
    """

    HOST = BlenderBlendshapeHost()

    TWEEN_GROUP = HOST.TWEEN_GROUP

    @property
    def base_obj(self) -> Optional[Any]:
        """The base mesh's object (``None`` unbound)."""
        return self._setup.base if self._setup else None

    @property
    def target_obj(self) -> Optional[Any]:
        """The target mesh's object (``None`` unbound, or with no target)."""
        return self._setup.target if self._setup else None

    @property
    def key_name(self) -> Optional[str]:
        """The master shape key's name: :attr:`blendshape`."""
        return self.blendshape


__all__ = ["BlendshapeAnimator"]
