"""Class constants that restate a pythontk name, held to its declaration.

Each keeps the literal so that importing its module does not import that name's, and
this reads the text (``ast``, nothing executed): a renamed constant, or a literal edited
on one side, fails here. Text only, so it runs under the Blender harness and the workspace
``.venv`` alike::

  blender --background --factory-startup --python blendertk/tests/test_restated_names.py
  python blendertk/tests/test_restated_names.py
"""

import ast
import os
import sys
import traceback
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def _text(node):
    """*node*'s value when it is a string literal, else ``None``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


try:
    import pythontk as ptk

    manifest = ptk.HandoffManifest
    # ---- the class constants restated so an import stays light (Added: 2026-12-05)
    # Read in a class body, ``ptk.MeshConvert`` imported numpy (~0.3 s) with
    # every LightmapRecords import, and ``ptk.HandoffManifest`` cost every
    # NodeUtils import ~0.08 s: each class states the literal, held here.
    package = Path(REPO, "blendertk")
    restated = {
        ("light_utils/lightmap_baker/lightmap_records.py", "LightmapRecords", "LIGHTMAP_INFO_PROP"): ptk.MeshConvert.LIGHTMAP_INFO_KEY,
        ("node_utils/_node_utils.py", "NodeUtils", "MAYA_NODE_TYPE_PROP"): manifest.NODE_TYPE_KEY,
    }
    found = {}
    for (rel, cls_name, attr), _want in restated.items():
        tree = ast.parse((package / rel).read_text(encoding="utf-8"))
        for cls in ast.walk(tree):
            if not (isinstance(cls, ast.ClassDef) and cls.name == cls_name):
                continue
            for node in cls.body:
                target = node.target if isinstance(node, ast.AnnAssign) else (
                    node.targets[0] if isinstance(node, ast.Assign) else None
                )
                if getattr(target, "id", None) == attr:
                    found[(rel, cls_name, attr)] = _text(node.value)
    check(
        "each restated class constant is a literal equal to its pythontk declaration",
        found == restated,
        {k[2]: (found.get(k), want) for k, want in restated.items() if found.get(k) != want},
    )
    import json
    import subprocess

    # Each module imported in a fresh interpreter: what its import loaded.
    probe = (
        "import importlib, json, sys; importlib.import_module(sys.argv[1]); "
        "print(json.dumps(sorted(m for m in sys.argv[2:] if m in sys.modules)))"
    )
    heavy = {
        "blendertk.light_utils.lightmap_baker.lightmap_records": [
            "pythontk.file_utils.mesh_convert._mesh_convert", "numpy",
        ],
        "blendertk.node_utils._node_utils": ["pythontk.core_utils.handoff.manifest"],
        "blendertk.mat_utils.render_opacity.render_effects": [
            "pythontk.file_utils.mesh_convert._mesh_convert", "numpy",
        ],
    }
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    loaded = {}
    for module, names in heavy.items():
        out = subprocess.run(
            [sys.executable, "-c", probe, module, *names],
            capture_output=True, text=True, env=env, timeout=120,
        )
        loaded[module] = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else out.stderr[-400:]
    check(
        "...so importing its module loads neither MeshConvert nor HandoffManifest",
        all(v == [] for v in loaded.values()),
        loaded,
    )

except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
