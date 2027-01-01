"""blendertk: importing any module of the package leaves the process running.

A panel host that finds its Slots classes by walking the package imports every module at startup,
and tolerates what fails to import (no Qt, no bpy). It cannot tolerate a module that calls
``sys.exit`` as it is imported: ``SystemExit`` is a ``BaseException``, passes every ``except
Exception`` and takes the application down (a script that ran on import did, 2026-07-17).

Run: blender --background --factory-startup --python blendertk/tests/test_module_imports.py
  or: python blendertk/tests/test_module_imports.py   (from the workspace .venv)
"""
import importlib
import os
import pkgutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import blendertk

    offenders, walked = [], 0
    for m in pkgutil.walk_packages(blendertk.__path__, prefix="blendertk.", onerror=lambda n: None):
        walked += 1
        try:
            importlib.import_module(m.name)
        except SystemExit as e:
            offenders.append(f"{m.name}: SystemExit({e.code})")
        except Exception:  # noqa: BLE001 - tolerated: Qt or bpy is not here
            pass
    check("the package was walked", walked > 100, walked)
    check("no module exits as it is imported", not offenders, "; ".join(offenders))
except BaseException as e:  # noqa: BLE001 - the walk itself exited before it finished
    check("the walk ends without an exit", False, repr(e))

for line in lines:
    print(line)
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
