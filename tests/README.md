# blendertk Test Suite

Run blendertk's suites in a Blender of the tooling's own, and write a new one.

## Before you start

- **Never a Blender a person opened.** `run_tests.py` launches a fresh `blender --background --factory-startup
  --python <suite>` per suite, or with `--reuse` one background Blender this tooling launched and keeps ([AGENTS.md](../AGENTS.md)).
- **A Blender install.** The runner takes `--blender`, else `BLENDERTK_BLENDER`, else the newest install, else
  `PATH`.
- **The workspace `.venv`** for the Qt-only suites: headless Blender ships no Qt binding.

| Path | What | How it runs |
|:---|:---|:---|
| `tests/test_*.py` | one suite per production module | `run_tests.py`, found by glob |
| `tests/blender_smoke_test.py` | the bootstrap and public-surface smoke test | with the suites |
| `tests/*_gui_check.py`, `tests/*_live_e2e.py` | GUI and end-to-end scripts | by hand only, never found |
| `tests/trials.py` | the scene tools held to `btk.Trial`, one line each | by `test_trial.py` |
| `tests/scene_states.py` | an object put in an awkward state: linked, put away, hidden for good, played by something | imported by suites |
| `tests/temp_tests/` | scratch: repro scripts, saved `.blend`s, renders | ad hoc |

## Steps

**Run the suites:**

```powershell
python run_tests.py                       # every suite (updates the README badge)
python run_tests.py bevel xform_utils     # named suites (the test_ prefix optional; no badge)
python run_tests.py --list                # the suites it finds
python run_tests.py --reuse               # in a kept background Blender (faster; a fresh run is the reference)
python run_tests.py --suite-timeout 900   # the per-suite kill timer (600 s by default; a suite that runs longer names its own in SUITE_TIMEOUTS)
python run_tests.py --no-badge            # no README badge update
```

One suite by hand: `blender --background --factory-startup --python tests\test_edit_utils.py`.
`Run-Tests.ps1` is a thin PowerShell wrapper that prefers the workspace `.venv`'s Python.

**Write a suite.** Each is a self-contained script a fresh headless Blender runs: no `base_test.py`, no
`conftest.py`. Copy an existing suite's `sys.path` header (the repo root, the sibling `pythontk`, and `uitk` for the
Qt suites), then:

```python
import traceback

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + detail) if detail else ''}")

try:
    import bpy
    import blendertk as btk
    check("decimate reduces faces", ...)
except Exception:
    lines.append(f"FAIL setup: {traceback.format_exc()}")

ok = all(not l.startswith("FAIL") for l in lines)
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== "
      f"({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})")
```

A new `test_*.py` is found with no registration. Name it as mayatk's suite for the same module, so parity stays
mechanical. A suite cleans up what it writes under `tests/temp_tests/`; repro and debug scripts live there, never in
a suite. A `unittest` suite (`test_click_debugger.py`) ends on `report_suite(__name__)` of `run_tests.py`, which runs
its tests and prints the sentinel.

## Check it worked

- **Each suite ends on one sentinel**, `===RESULT: PASS|FAIL===`, with its `(ok/attempted)` tally or `(skipped)`.
  The totals count individual checks, as every sibling package does
  ([TEST_BADGE_STANDARD](https://github.com/m3trik/m3trik/blob/main/docs/design/TEST_BADGE_STANDARD.md)).
- **A suite without its sentinel failed**, however green its checks: a crash or import error before it is charged
  one failure, a hung suite is killed at its timer and charged one, and a pass with zero checks is flagged silent.
- **A Qt-only suite** (`test_blender_ui_handler.py`, `test_blender_native_menus.py`, `test_cancel_provider.py`, the
  panel harnesses) prints `(skipped)` under Blender, and the runner runs it again under the `.venv`; that result
  counts. These sandbox QSettings through `uitk/tests/conftest.py` and refuse to run without it.
- **The exit code** is 1 when any suite failed; the `docs/README.md` badge moves only on a full, unscoped run.

## Links

- [mayatk's test suite](https://github.com/m3trik/mayatk/blob/main/tests/README.md), whose suite names this one
  mirrors.
