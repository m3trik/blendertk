# !/usr/bin/python
# coding=utf-8
"""Every Blender host adapter satisfies the pythontk Protocol it implements.

pythontk declares each host seam as a ``runtime_checkable`` ``<Domain>Host``
Protocol beside its model (its own ``test_host_seams`` holds that rule); this is
the Blender half, mirror of mayatk's ``tests/mock_tests/test_host_adapters.py``:
each adapter blendertk binds, built in a fresh headless Blender, is an instance
of its Protocol, so a member a Protocol gains is a member every adapter has. The
roster is checked against the seams pythontk exports: a new seam needs its row
here. Added: 2026-11-01
"""
import importlib
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for _path in (REPO, os.path.join(MONO, "pythontk")):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def _adapter(module, name):
    return lambda: getattr(importlib.import_module(module), name)()


#: ``(Protocol, what builds the adapter)`` for every seam blendertk implements.
ADAPTERS = (
    ("ShotsHost", _adapter("blendertk.anim_utils.shots._shots", "BlenderShotsHost")),
    (
        "ShotTransferHost",
        lambda: _adapter("blendertk.anim_utils.shots._shots", "BlenderShotsHost")().transfer(),
    ),
    (
        "KeyStashHost",
        _adapter("blendertk.anim_utils.key_stash._key_stash", "BlenderKeyStashHost"),
    ),
    (
        "BlendshapeHost",
        _adapter(
            "blendertk.anim_utils.blendshape_animator.blendshape_host",
            "BlenderBlendshapeHost",
        ),
    ),
    (
        "SidecarHost",
        _adapter("blendertk.env_utils.hierarchy_sync.scene_data_sidecar", "BlenderSidecarHost"),
    ),
    (
        "HierarchySyncHost",
        _adapter(
            "blendertk.env_utils.hierarchy_sync.hierarchy_sync_session",
            "BlenderHierarchySyncHost",
        ),
    ),
    (
        "AutoInstancerHost",
        _adapter(
            "blendertk.core_utils.auto_instancer._auto_instancer", "BlenderAutoInstancerHost"
        ),
    ),
    (
        "AssemblyReconstructorHost",
        _adapter(
            "blendertk.core_utils.auto_instancer.assembly_reconstructor",
            "BlenderAssemblyReconstructorHost",
        ),
    ),
    (
        "GeometryMatcherHost",
        _adapter(
            "blendertk.core_utils.auto_instancer.geometry_matcher", "BlenderGeometryMatcherHost"
        ),
    ),
    (
        "WorkspaceMapHost",
        _adapter("blendertk.env_utils.workspace_map", "BlenderWorkspaceMapHost"),
    ),
    (
        "LightRigHost",
        _adapter("blendertk.light_utils.light_rig", "BlenderLightRigHost"),
    ),
    (
        "ShadowRigHost",
        _adapter("blendertk.rig_utils.shadow_rig._shadow_rig", "BlenderShadowRigHost"),
    ),
    (
        "LightmapHost",
        _adapter("blendertk.light_utils.lightmap_baker._lightmap_host", "BlenderLightmapHost"),
    ),
    (
        "ProbeHost",
        _adapter("blendertk.light_utils.lightmap_baker._probe_placement", "BlenderProbeHost"),
    ),
    (
        "ProbeMesh",
        _adapter("blendertk.light_utils.lightmap_baker._probe_placement", "BlenderProbeHost"),
    ),
    (
        "SequenceHost",
        _adapter("blendertk.anim_utils.playblast_exporter", "BlenderPlayblastHost"),
    ),
    (
        "EmissiveGroupsHost",
        _adapter("blendertk.mat_utils.emissive_groups", "BlenderEmissiveGroups"),
    ),
    (
        "CollectHost",
        _adapter("blendertk.mat_utils.texture_path_editor", "TexturePathEditor"),
    ),
    (
        "MapBakeHost",
        _adapter("blendertk.mat_utils.marmoset_bridge.marmoset_bake", "BlenderMapBakeHost"),
    ),
    (
        "ForeignSceneHost",  # MayaSceneImport.SCENE_HOST
        _adapter("blendertk.env_utils.maya_bridge._scene_import", "_SceneHost"),
    ),
    (
        "TransferHost",
        _adapter(
            "blendertk.uv_utils.texture_combine._transfer_host", "BlenderTransferHost"
        ),
    ),
    (
        "TextureCombineHost",
        _adapter("blendertk.uv_utils.texture_combine._combine_host", "BlenderCombineHost"),
    ),
    (
        "MeshPairingHost",
        _adapter("blendertk.uv_utils.texture_transfer", "_PairingHost"),
    ),
    (
        "CensusHost",
        _adapter("blendertk.env_utils.scene_census", "_BlenderCensusHost"),
    ),
    (
        "TrialHost",
        _adapter("blendertk.testing.trial_host", "BlenderTrialHost"),
    ),
    (
        "OperationHost",  # the ``blender`` runner blendertk registers
        lambda: importlib.import_module(
            "blendertk.env_utils.blender_scene_files"
        ).BlenderSceneFiles.operation_host(),
    ),
)


class TestHostAdapters(unittest.TestCase):
    def test_every_adapter_satisfies_its_protocol(self):
        import pythontk as ptk

        for protocol, build in ADAPTERS:
            with self.subTest(protocol=protocol):
                seam = getattr(ptk, protocol, None)
                if seam is None:  # a pythontk older than the seam
                    self.skipTest(f"this pythontk exports no {protocol}")
                self.assertIsInstance(build(), seam)

    def test_the_lightmap_baker_has_what_its_rules_use(self):
        """Its host half is a subclass, so no Protocol lists what that half brings."""
        import pythontk as ptk

        baker = importlib.import_module("blendertk.light_utils.lightmap_baker.lightmap_baker").LightmapBaker()
        used = ptk.LightmapBakerBase.HOST_MEMBERS
        self.assertEqual([name for name in used if not hasattr(baker, name)], [])

    def test_every_seam_pythontk_exports_has_a_row(self):
        import pythontk as ptk

        seams = {
            name
            for name in ptk.__all__
            if name.endswith("Host")
            and not name.startswith("Pure")
            and getattr(getattr(ptk, name), "_is_protocol", False)
        }
        self.assertEqual(sorted(seams - {p for p, _build in ADAPTERS}), [])


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    report_suite(__name__)
