"""blendertk doc examples headless test -- every code example in the docs binds to the
live API.

pythontk's ``DocAudit`` checks each fenced Python block of every page under ``docs/``
against the live objects: the block parses, every attribute chain rooted in a known
name (``btk``, ``ptk``) resolves, every keyword binds where the call is rooted so, and
every ``from blendertk... import`` exposes its names. A rename fails here instead of
teaching the old call. The surface imports without Blender, so it runs under the
Blender harness and the workspace ``.venv`` alike::

  blender --background --factory-startup --python blendertk/tests/test_doc_examples.py
  python blendertk/tests/test_doc_examples.py
"""

import os
import sys
import traceback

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


try:
    import pythontk
    from pythontk import DocAudit

    import blendertk

    roots = {"btk": blendertk, "blendertk": blendertk, "ptk": pythontk, "pythontk": pythontk}
    docs = []
    for folder, _, names in os.walk(os.path.join(REPO, "docs")):
        docs.extend(os.path.join(folder, name) for name in names if name.endswith(".md"))
    check("the docs are found", len(docs) > 1, len(docs))
    for path in sorted(docs):
        with open(path, encoding="utf-8") as handle:
            problems = DocAudit.audit_markdown(handle.read(), roots)
        check(f"{os.path.relpath(path, REPO)}: its examples bind to the live API", not problems, "; ".join(problems))

except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
