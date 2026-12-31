# !/usr/bin/python
# coding=utf-8
"""Blender's export bracket runs the golden steps, in their order.

``FbxUtils``' bracket is each host's own; what keeps the two one bracket is the
trace pythontk holds (``Conformance.cases("export_bracket")``), which this is the
Blender half of: the bracket driven on pythontk's stubs. Mirror of mayatk's
``tests/mock_tests/test_export_bracket.py``.
Added: 2026-12-24
"""

import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for _path in (REPO, os.path.join(MONO, "pythontk")):
    if _path not in sys.path:
        sys.path.insert(0, _path)


#: The bracket traits Blender has: none. Its write is handed its objects, so no
#: selection is the export set, and its undo is a state its operators push, so no
#: commit is a step of its own. Maya has both; why each matters is the document's
#: ``traits``.
TRAITS = ()


class TestExportBracket(unittest.TestCase):
    def test_each_case_runs_the_golden_steps(self):
        import pythontk as ptk
        from pythontk.core_utils.engines.scene_export._bracket_conformance import (
            BracketStubStore,
        )

        from blendertk.env_utils.fbx_utils import FbxUtils
        from blendertk.node_utils import data_nodes

        golden = ptk.Conformance.provider("export_bracket")
        with mock.patch.multiple(FbxUtils, **golden.attributes()), mock.patch.object(
            data_nodes, "DataNodes", BracketStubStore
        ):
            for case in golden.cases()["cases"]:
                with self.subTest(case["name"]):
                    self.assertEqual(
                        golden.trace(FbxUtils, case["name"]),
                        golden.steps(case, TRAITS),
                    )


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    from run_tests import report_suite

    report_suite(__name__)
