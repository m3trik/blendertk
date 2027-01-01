# !/usr/bin/python
# coding=utf-8
"""BlenderSceneFiles -- the ``blender`` operation host: calls in a Blender the tooling starts.

blendertk's runner for ``python -m pythontk ops`` and every other front end of
``ptk.OperationCatalog``: an operation declared with ``host="blender"`` (see
``blendertk/operations.py``) runs in a NEW ``blender --background
--factory-startup`` per call, or, for a front end that lives long (the MCP
server), in the one such Blender ``ptk.SessionOperationHost`` keeps for its
session; never in a Blender a person has open (session safety by
construction: Blender has no port to reach a running one by).
:meth:`BlenderSceneFiles.operation_host` is the ``ptk.BatchOperationHost``
registered under the ``pythontk.operation_hosts`` entry points, and what our own
code starts a Blender with (``ptk.PythonConsole.run_in``); the class
itself is the ``ptk.SceneFiles`` that runner builds inside Blender: it opens
the request's .blend and saves it when a finished live run changed it.
Mirror of mayatk's ``MayaSceneFiles``.

``BlenderWindowSceneFiles`` is the same runner in a whole Blender, window and all,
for what a background one does not do: a viewport, a window's checks, a recording.
It is hidden unless someone asks to see it. Mirror of ``MayaWindowSceneFiles``.
"""

from typing import Callable, List, Mapping, Optional, Sequence

import pythontk as ptk


class BlenderSceneFiles:
    """A batch run's .blend, inside a fresh Blender (see the module docstring)."""

    #: How a Blender is found: ``$BLENDER_EXE`` / ``$BLENDER``, ``PATH`` and the
    #: OS's app registry, then every OS's install roots, the newest version first.
    APP = ptk.AppSpec(
        name="Blender",
        env_vars=("BLENDER_EXE", "BLENDER"),
        app_names=("blender",),
        scan_globs=(
            r"{program_files}\Blender Foundation\Blender *\blender.exe",
            "/Applications/Blender*.app/Contents/MacOS/Blender",
            "/opt/blender*/blender",
            "/usr/local/blender*/blender",
            "/usr/share/blender*/blender",
            "~/blender-*/blender",
        ),
    )

    #: Whether what this Blender holds has changes no file has: the kept
    #: instance's own ledger. Not read from ``bpy.data.is_dirty``: in background
    #: Blender (5.1, measured) a data-API edit never sets that flag and a save
    #: never clears it once set, so it can say neither (a person's GUI Blender
    #: is answered from the flag and the scene's content instead:
    #: ``EnvUtils.scene_has_unsaved_changes``). A live change sets it
    #: (``changed``); a save of the open file or a load, the code's own
    #: included, clears it; a copy saved elsewhere does not.
    _held = False

    def __init__(self) -> None:
        import bpy
        from bpy.app.handlers import persistent

        for handlers, handler in (
            (bpy.app.handlers.save_post, BlenderSceneFiles._saved),
            (bpy.app.handlers.load_post, BlenderSceneFiles._loaded),
        ):
            if handler not in handlers:  # once per Blender, however often built
                handlers.append(persistent(handler))

    @staticmethod
    def _saved(path: str = "", *_args) -> None:
        """``save_post``: the open file saved where it is clears the ledger."""
        import os

        import bpy

        def key(name: str) -> str:
            return os.path.normcase(os.path.abspath(name)) if name else ""

        if not path or key(path) == key(bpy.data.filepath):
            BlenderSceneFiles._held = False

    @staticmethod
    def _loaded(*_args) -> None:
        """``load_post``: a file opened replaces what was held."""
        BlenderSceneFiles._held = False

    @classmethod
    def find_blender(cls) -> Optional[str]:
        """The Blender a run starts (:attr:`APP`), or ``None`` when none is installed."""
        return cls.APP.resolve()

    @classmethod
    def operation_host(
        cls,
        app: Optional[str] = None,
        timeout: Optional[float] = 600.0,
        env: Optional[Mapping[str, str]] = None,
        on_output: Optional[Callable[[str], None]] = None,
    ) -> "ptk.BatchOperationHost":
        """The ``blender`` runner: a fresh background Blender per call
        (``pythontk.operation_hosts``).

        Parameters:
            app: The Blender to run (default: :meth:`find_blender`'s, looked for per call).
            timeout: Seconds a run may take.
            env: Its environment (default: this process's).
            on_output: Called with what it prints, as it comes.
        """
        return ptk.BatchOperationHost(
            app or cls.find_blender,
            timeout=timeout,
            env=env,
            on_output=on_output,
            scene_files="blendertk:BlenderSceneFiles",
            launch_args=lambda script: ["--background", "--factory-startup", "--python", script],
            packages=("blendertk", "uitk"),  # uitk's panel stage works a tool in it
        )

    def open(self, paths: Sequence[str]) -> None:
        """Open the one .blend *paths* names (Blender holds one file at a time).

        Raises:
            ValueError: More than one file was asked for.
        """
        import bpy

        if len(paths) > 1:
            raise ValueError(f"Blender opens one .blend per run; the request names {len(paths)}")
        for path in paths:
            bpy.ops.wm.open_mainfile(filepath=path)

    def modified(self) -> List[str]:
        """The open .blend, when it has unsaved changes."""
        import bpy

        path = bpy.data.filepath
        return [path] if path and self._held else []

    def unsaved(self) -> bool:
        """Whether the open .blend (a new one included) has changes no file has."""
        return self._held

    def changed(self) -> None:
        """Mark what this Blender holds changed (``ptk.SceneFiles``): before a
        live run of code, after one whose journal names a change."""
        BlenderSceneFiles._held = True

    def save(self, paths: Sequence[str]) -> None:
        """Save the open .blend where it is (Blender keeps its ``.blend1`` backup)."""
        import bpy

        if paths:
            bpy.ops.wm.save_mainfile()

    def close(self) -> None:
        """Nothing to release: Blender exits when the script returns."""


class BlenderWindowSceneFiles(BlenderSceneFiles):
    """A batch run's .blend, inside a whole Blender started for it (see the module docstring).

    Its window opens where no one sees it (:meth:`operation_host`), on Blender's
    own defaults, and what is saved as a preference or beside them (a tool's
    panel state) goes to a scratch configuration, never the person's. A script is
    let in from a timer, once the window is up: there ``bpy.context.window`` is
    ``None``, so an operator that needs one runs under
    ``bpy.context.temp_override(window=...)``.
    """

    def __init__(self) -> None:
        import os

        import bpy

        super().__init__()
        # Read by Blender each time it asks for the folder, so it holds from here on.
        folder = ptk.TempArtifacts("blender_config", policy="session").dir_path()
        os.environ["BLENDER_USER_CONFIG"] = folder
        # Its two-minute copies of the open file would land in the person's temp folder.
        bpy.context.preferences.filepaths.use_auto_save_temporary_files = False

    @classmethod
    def operation_host(
        cls,
        app: Optional[str] = None,
        timeout: Optional[float] = 600.0,
        env: Optional[Mapping[str, str]] = None,
        on_output: Optional[Callable[[str], None]] = None,
        show: bool = False,
    ) -> "ptk.BatchOperationHost":
        """The runner: a whole Blender per call, ended with it.

        Parameters:
            app: The Blender to run (default: :meth:`find_blender`'s, looked for per call).
            timeout: Seconds a run may take.
            env: Its environment (default: this process's).
            on_output: Called with what it prints, as it comes.
            show: Open its window on the person's screen. Without it the window is
                where no one sees it (Windows: a private desktop,
                ``ptk.AppLauncher.run``) and takes neither their focus nor their input.
        """
        return ptk.BatchOperationHost(
            app or cls.find_blender,
            timeout=timeout,
            env=ptk.AppLauncher.window_environ(env) if show else env,  # a hidden one gets it as it is launched
            on_output=on_output,
            hidden=not show,
            scene_files="blendertk:BlenderWindowSceneFiles",
            launch_args=cls._launch_args,
            packages=("blendertk", "uitk"),
        )

    @staticmethod
    def _launch_args(script: str) -> List[str]:
        """Blender's arguments that run *script* once its window is up, and end Blender however the script ends."""
        code = (
            "import bpy, runpy\n"
            "def run():\n"
            "    try:\n"
            f"        runpy.run_path({script!r}, run_name='__main__')\n"
            "    finally:\n"
            "        __import__('blendertk').BlenderWindowSceneFiles._end()\n"
            # Persistent: the run opens files, and a file opened drops the other timers.
            "bpy.app.timers.register(run, first_interval=0.5, persistent=True)"
        )
        return ["--factory-startup", "--python-expr", code]

    @staticmethod
    def _end() -> None:
        """End this process at once, its temp folder removed: a Blender that quits
        writes ``quit.blend`` over the person's last session."""
        import shutil

        import bpy

        shutil.rmtree(bpy.app.tempdir, ignore_errors=True)
        ptk.ProcessExit.hard_exit(0)
