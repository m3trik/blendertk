"""Names the Maya bridge's templates restate, held to their declarations.

The templates run in mayapy, where blendertk is never importable and pythontk
only sometimes is: each keeps its literal, and this reads the templates' text
(``ast``, nothing executed) and holds every literal to the one constant it
restates, so a renamed constant, or a literal edited on one side, fails here
instead of reaching Maya as a key nobody reads. A class constant that restates
a pythontk name, so importing its module does not import that name's, is held
the same way. Text only, so it runs under the Blender harness and the workspace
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

TEMPLATES = Path(REPO, "blendertk", "env_utils", "maya_bridge", "templates")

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


def _dict_keys(node):
    """The literal keys of dict display *node*, through ``**{...}`` unpacks
    (either branch of a conditional one)."""
    keys = []
    for key, value in zip(node.keys, node.values):
        if key is None:
            branches = (value.body, value.orelse) if isinstance(value, ast.IfExp) else (value,)
            for branch in branches:
                if isinstance(branch, ast.Dict):
                    keys += _dict_keys(branch)
        elif _text(key) is not None:
            keys.append(key.value)
    return keys


try:
    import pythontk as ptk

    manifest = ptk.HandoffManifest
    trees = {
        p.name: ast.parse(p.read_text(encoding="utf-8"))
        for p in sorted(TEMPLATES.glob("*.py"))
    }

    # ---- the sidecar's suffix (Added: 2026-12-04) ----------------------------
    # A path plus a ``.json`` literal is the payload's sidecar.
    suffixes = [
        (name, node.lineno, node.right.value)
        for name, tree in trees.items()
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Add)
        and isinstance(node.left, ast.Name)
        and (_text(node.right) or "").endswith(".json")
    ]
    check(
        "every sidecar path appends HandoffManifest.SUFFIX",
        suffixes and all(s == manifest.SUFFIX for _n, _l, s in suffixes),
        [s for s in suffixes if s[2] != manifest.SUFFIX] or len(suffixes),
    )

    # ---- the sidecar's keys (Added: 2026-12-04) ------------------------------
    # Each sidecar a template writes: the dict holding its __MANIFEST_VERSION__,
    # plus each key stored into it after; the Maya side spells instances as paths.
    allowed = {manifest.VERSION_KEY, manifest.FORMAT_KEY, *manifest.SECTIONS}
    writers, spellings = [], []
    for name, tree in trees.items():
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef):
                continue
            for assign in ast.walk(func):
                if not (
                    isinstance(assign, ast.Assign)
                    and isinstance(assign.value, ast.Dict)
                    and any(
                        isinstance(v, ast.Name) and v.id == "__MANIFEST_VERSION__"
                        for v in assign.value.values
                    )
                ):
                    continue
                target = assign.targets[0].id
                keys = _dict_keys(assign.value) + [
                    node.slice.value
                    for node in ast.walk(func)
                    if isinstance(node, ast.Subscript)
                    and isinstance(node.ctx, ast.Store)
                    and getattr(node.value, "id", None) == target
                    and _text(node.slice) is not None
                ]
                writers.append((name, func.name, sorted(set(keys) - allowed)))
                spellings += [
                    v.value
                    for k, v in zip(assign.value.keys, assign.value.values)
                    if _text(k) == manifest.FORMAT_KEY
                ]
    check(
        "the FBX and USD sidecars name only HandoffManifest's keys and sections",
        len(writers) >= 2 and not any(extra for _n, _f, extra in writers),
        writers,
    )
    check(
        "the instances are spelled HandoffManifest.FORMAT_PATHS",
        spellings and set(spellings) == {manifest.FORMAT_PATHS},
        spellings,
    )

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
