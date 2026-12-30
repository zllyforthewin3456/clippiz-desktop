from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from clippiz_win import console, diagnostics


class ConsoleTests(unittest.TestCase):
    def test_cli_needs_console_classification(self) -> None:
        for gui_args in (
            [],
            ["--minimized"],
            ["gui"],
            ["gui", "--minimized"],
            ["--minimized", "gui"],
        ):
            with self.subTest(gui_args=gui_args):
                self.assertFalse(console.cli_needs_console(gui_args))
        for cli_args in (
            ["--version"],
            ["--help"],
            ["status"],
            ["status", "--json"],
            ["clips", "--json"],
            ["doctor"],
            ["save", "30"],
            ["--minimized", "save"],
            ["start-capture"],
            ["unknown-command"],
        ):
            with self.subTest(cli_args=cli_args):
                self.assertTrue(console.cli_needs_console(cli_args))

    def test_frozen_console_attaches_for_cli_only(self) -> None:
        streams = {"stdout": None, "stderr": None, "stdin": None}
        opened: list[str] = []
        calls: list[str] = []

        def attach():
            calls.append("attach")
            return True

        def opener(name):
            opened.append(name)
            return io.StringIO()

        changed = console.setup_frozen_console(
            ["status"],
            platform="nt",
            frozen=True,
            attach=attach,
            console_available=lambda: False,
            open_stream=opener,
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertTrue(changed)
        self.assertEqual(calls, ["attach"])
        self.assertEqual(opened, ["stdout", "stderr", "stdin"])
        self.assertIsInstance(streams["stdout"], io.StringIO)
        self.assertIsInstance(streams["stderr"], io.StringIO)
        self.assertIsInstance(streams["stdin"], io.StringIO)

        for gui_args in ([], ["--minimized"], ["gui"], ["gui", "--minimized"]):
            streams = {"stdout": None, "stderr": None, "stdin": None}
            calls = []
            opened = []
            changed = console.setup_frozen_console(
                gui_args,
                platform="nt",
                frozen=True,
                attach=attach,
                open_stream=opener,
                get_stream=streams.get,
                set_stream=streams.__setitem__,
            )
            self.assertFalse(changed)
            self.assertEqual(calls, [])
            self.assertEqual(opened, [])

    def test_frozen_console_no_flash_without_parent_console(self) -> None:
        streams = {"stdout": None, "stderr": None, "stdin": None}
        opened: list[str] = []
        changed = console.setup_frozen_console(
            ["--version"],
            platform="nt",
            frozen=True,
            attach=lambda: False,
            console_available=lambda: False,
            open_stream=lambda name: opened.append(name) or io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertFalse(changed)
        self.assertEqual(opened, [])

        # Redirected stdout/stderr handles still work without a console.
        streams = {"stdout": None, "stderr": None, "stdin": None}
        redirected: list[str] = []
        changed = console.setup_frozen_console(
            ["status", "--json"],
            platform="nt",
            frozen=True,
            attach=lambda: False,
            console_available=lambda: False,
            open_stream=lambda name: opened.append(name) or io.StringIO(),
            open_redirected=lambda name: redirected.append(name) or io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertTrue(changed)
        self.assertEqual(opened, [])
        self.assertEqual(redirected, ["stdout", "stderr", "stdin"])
        self.assertIsInstance(streams["stdout"], io.StringIO)

        # PyInstaller/windowed devnull placeholders are replaced too.
        class _NullStream:
            name = "nul"

        streams = {
            "stdout": _NullStream(),
            "stderr": _NullStream(),
            "stdin": None,
        }
        changed = console.setup_frozen_console(
            ["doctor"],
            platform="nt",
            frozen=True,
            attach=lambda: True,
            console_available=lambda: False,
            open_stream=lambda name: io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertTrue(changed)
        self.assertIsInstance(streams["stdout"], io.StringIO)
        self.assertIsInstance(streams["stderr"], io.StringIO)

        # Already attached console opens missing streams.
        streams = {"stdout": None, "stderr": None, "stdin": None}
        changed = console.setup_frozen_console(
            ["--version"],
            platform="nt",
            frozen=True,
            attach=lambda: False,
            console_available=lambda: True,
            open_stream=lambda name: io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertTrue(changed)
        self.assertIsInstance(streams["stdout"], io.StringIO)
        self.assertIsInstance(streams["stderr"], io.StringIO)

    def test_frozen_console_skips_non_windows_and_source_runs(self) -> None:
        streams = {"stdout": None, "stderr": None, "stdin": None}
        opened: list[str] = []

        def unexpected(*_args, **_kwargs):
            raise AssertionError("must not run for source/non-Windows")

        self.assertFalse(
            console.setup_frozen_console(
                ["status"], platform="posix", frozen=True, attach=unexpected
            )
        )
        self.assertFalse(
            console.setup_frozen_console(
                ["status"], platform="nt", frozen=False, attach=unexpected
            )
        )
        self.assertFalse(opened)

    def test_configure_stream_errors_marks_existing_streams_replace(self) -> None:
        fake_stdout = mock.Mock()
        fake_stderr = mock.Mock()
        with mock.patch.object(console.sys, "stdout", fake_stdout), mock.patch.object(
            console.sys, "stderr", fake_stderr
        ):
            console.configure_stream_errors()
        fake_stdout.reconfigure.assert_called_once_with(errors="replace")
        fake_stderr.reconfigure.assert_called_once_with(errors="replace")

    def test_configure_stream_errors_and_frozen_console_edge_cases(self) -> None:
        with mock.patch.object(console.sys, "stdout", None), mock.patch.object(
            console.sys, "stderr", mock.Mock()
        ):
            console.sys.stderr.reconfigure.side_effect = OSError("no")
            console.configure_stream_errors()
            console.sys.stderr.reconfigure.assert_called_once_with(errors="replace")

        # Existing healthy streams need no work at all.
        streams = {
            "stdout": io.StringIO(),
            "stderr": io.StringIO(),
            "stdin": io.StringIO(),
        }
        self.assertFalse(
            console.setup_frozen_console(
                ["status"],
                platform="nt",
                frozen=True,
                attach=lambda: False,
                get_stream=streams.get,
                set_stream=streams.__setitem__,
            )
        )

        # Closed stream is treated as missing; attach returning False and
        # console_available raising falls back to redirected streams.
        class Closed(io.StringIO):
            closed = True

        streams = {"stdout": Closed(), "stderr": None, "stdin": None}

        def bad_probe():
            raise RuntimeError("probe failed")

        changed = console.setup_frozen_console(
            ["status"],
            platform="nt",
            frozen=True,
            attach=lambda: (_ for _ in ()).throw(RuntimeError("attach failed")),
            console_available=bad_probe,
            open_redirected=lambda name: io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertTrue(changed)
        self.assertIsInstance(streams["stdout"], io.StringIO)
        self.assertNotIsInstance(streams["stdout"], Closed)

        # Console opener failures fall back to redirected handles; all
        # failures are tolerated without raising.
        streams = {"stdout": None, "stderr": None, "stdin": None}
        changed = console.setup_frozen_console(
            ["doctor"],
            platform="nt",
            frozen=True,
            attach=lambda: True,
            console_available=lambda: False,
            open_stream=lambda name: (_ for _ in ()).throw(OSError("no console")),
            open_redirected=lambda name: (_ for _ in ()).throw(
                RuntimeError("no redirect")
            ),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertFalse(changed)
        self.assertTrue(all(value is None for value in streams.values()))

        # When open_stream is injected but open_redirected is not, the native
        # redirect wrapper is not used.
        streams = {"stdout": None, "stderr": None, "stdin": None}
        changed = console.setup_frozen_console(
            ["status"],
            platform="nt",
            frozen=True,
            attach=lambda: False,
            console_available=lambda: False,
            open_stream=lambda name: io.StringIO(),
            get_stream=streams.get,
            set_stream=streams.__setitem__,
        )
        self.assertFalse(changed)

        # Native helper fallbacks on non-Windows return False.
        if os.name != "nt":
            self.assertFalse(console._attach_parent_process())
            self.assertFalse(console._console_available())
            self.assertIsNone(console._open_redirected_stream("stdout"))

    def test_native_console_helpers_with_mocked_windows_apis(self) -> None:
        import builtins
        import ctypes
        import os
        import sys
        from types import SimpleNamespace

        class FakeFunc:
            def __init__(self, fn):
                self.fn = fn
                self.argtypes = None
                self.restype = None
            def __call__(self, *args, **kwargs):
                return self.fn(*args, **kwargs)

        kernel = SimpleNamespace(
            AttachConsole=FakeFunc(lambda pid: 1),
            GetConsoleWindow=FakeFunc(lambda: 123),
        )
        fake_ctypes = SimpleNamespace(
            WinDLL=lambda name, use_last_error=True: kernel,
        )
        # Use the real ctypes wintypes for type annotations.
        import ctypes.wintypes as ctypes_wintypes

        fake_ctypes.wintypes = ctypes_wintypes
        fake_ctypes.DWORD = ctypes.c_uint
        fake_ctypes.BOOL = ctypes.c_int
        fake_ctypes.HANDLE = ctypes.c_void_p
        fake_ctypes.POINTER = ctypes.POINTER
        fake_ctypes.byref = ctypes.byref
        fake_ctypes.c_void_p = ctypes.c_void_p
        fake_os = SimpleNamespace(
            name="nt",
            fdopen=os.fdopen,
            O_WRONLY=os.O_WRONLY,
            O_RDONLY=os.O_RDONLY,
        )
        with (
            mock.patch.object(console, "os", fake_os),
            mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}),
        ):
            self.assertTrue(console._attach_parent_process())
            self.assertTrue(console._console_available())
        kernel.AttachConsole = FakeFunc(lambda pid: 0)
        kernel.GetConsoleWindow = FakeFunc(lambda: 0)
        with (
            mock.patch.object(console, "os", fake_os),
            mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}),
        ):
            self.assertFalse(console._attach_parent_process())
            self.assertFalse(console._console_available())
        kernel.AttachConsole = FakeFunc(lambda pid: (_ for _ in ()).throw(RuntimeError("boom")))
        with (
            mock.patch.object(console, "os", fake_os),
            mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}),
        ):
            self.assertFalse(console._attach_parent_process())

        # _open_console_stream opens CONOUT$/CONIN$ with text streams.
        opened = []
        def fake_open(path, mode="r", **kwargs):
            opened.append((path, mode, kwargs))
            return io.StringIO()
        with mock.patch.object(builtins, "open", side_effect=fake_open):
            out = console._open_console_stream("stdout")
            err = console._open_console_stream("stderr")
            inp = console._open_console_stream("stdin")
        self.assertIsInstance(out, io.StringIO)
        self.assertIsInstance(err, io.StringIO)
        self.assertIsInstance(inp, io.StringIO)
        self.assertEqual([item[0] for item in opened], ["CONOUT$", "CONOUT$", "CONIN$"])
        self.assertEqual(opened[0][1], "w")
        self.assertEqual(opened[2][1], "r")

        # _open_redirected_stream success path with fake kernel32/msvcrt.
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "stdout.txt"
            in_path = Path(tmp) / "stdin.txt"
            in_path.write_text("hello", encoding="utf-8")
            fds = []
            def open_osfhandle(handle, flags):
                if flags == os.O_RDONLY:
                    fd = os.open(str(in_path), os.O_RDONLY)
                else:
                    fd = os.open(str(out_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
                fds.append(fd)
                return fd

            state = {"get_std": 5, "file_type": 2, "dup_ok": 1, "closed": []}
            kernel2 = SimpleNamespace()

            def duplicate(proc, handle, target_proc, target_ptr, access, inherit, flags):
                if not state["dup_ok"]:
                    return 0
                target_ptr._obj.value = 12345
                return 1

            kernel2.GetStdHandle = FakeFunc(lambda sid: state["get_std"])
            kernel2.GetFileType = FakeFunc(lambda handle: state["file_type"])
            kernel2.GetCurrentProcess = FakeFunc(lambda: 9)
            kernel2.DuplicateHandle = FakeFunc(duplicate)
            kernel2.CloseHandle = FakeFunc(
                lambda handle: state["closed"].append(handle) or 1
            )
            fake_ctypes2 = SimpleNamespace(
                WinDLL=lambda name, use_last_error=True: kernel2,
                wintypes=ctypes_wintypes,
                POINTER=ctypes.POINTER,
                byref=ctypes.byref,
                c_void_p=ctypes.c_void_p,
            )
            fake_msvcrt = SimpleNamespace(open_osfhandle=open_osfhandle)
            with (
                mock.patch.object(console, "os", fake_os),
                mock.patch.dict(
                    sys.modules,
                    {"ctypes": fake_ctypes2, "msvcrt": fake_msvcrt},
                ),
            ):
                stdout = console._open_redirected_stream("stdout")
                self.assertIsNotNone(stdout)
                stdout.write("out")
                stdout.flush()
                stdout.close()
                self.assertEqual(out_path.read_text(encoding="utf-8"), "out")
                stdin = console._open_redirected_stream("stdin")
                self.assertIsNotNone(stdin)
                self.assertEqual(stdin.read(), "hello")
                stdin.close()

                # Missing/invalid handles and file types return None.
                state["get_std"] = 0
                self.assertIsNone(console._open_redirected_stream("stdout"))
                state["get_std"] = -1
                self.assertIsNone(console._open_redirected_stream("stdout"))
                state["get_std"] = 5
                state["file_type"] = 0
                self.assertIsNone(console._open_redirected_stream("stdout"))
                state["file_type"] = 2
                state["dup_ok"] = 0
                self.assertIsNone(console._open_redirected_stream("stdout"))

                # open_osfhandle failure closes duplicated handle.
                state["dup_ok"] = 1
                def fail_open(handle, flags):
                    raise OSError("bad handle")
                fake_msvcrt.open_osfhandle = fail_open
                before = len(state["closed"])
                self.assertIsNone(console._open_redirected_stream("stdout"))
                self.assertEqual(len(state["closed"]), before + 1)
                fake_msvcrt.open_osfhandle = lambda handle, flags: (_ for _ in ()).throw(RuntimeError("boom"))
                self.assertIsNone(console._open_redirected_stream("stdout"))


class DiagnosticsTests(unittest.TestCase):
    def test_write_error_log_appends_and_never_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "logs" / "clippiz-error.log"
            first = diagnostics.write_error_log(
                "Startup failed", "Traceback: boom", log_path=log
            )
            self.assertEqual(first, log)
            diagnostics.write_error_log(
                "Second", "details", log_path=log
            )
            text = log.read_text(encoding="utf-8")
            self.assertIn("Startup failed", text)
            self.assertIn("Traceback: boom", text)
            self.assertIn("Second", text)

            blocker = root / "blocker"
            blocker.write_text("file", encoding="utf-8")
            self.assertIsNone(
                diagnostics.write_error_log(
                    "ctx", "detail", log_path=blocker / "error.log"
                )
            )

    def test_install_excepthook_logs_and_delegates(self) -> None:
        seen = []
        previous = lambda *args: seen.append(args)
        old_hook = diagnostics.sys.excepthook
        try:
            diagnostics.install_excepthook(previous)
            with mock.patch.object(diagnostics, "write_error_log") as writer:
                try:
                    raise RuntimeError("boom")
                except RuntimeError:
                    import sys

                    diagnostic_sys = diagnostics.sys
                    exc_info = diagnostic_sys.exc_info()
                    diagnostics.sys.excepthook(*exc_info)
                writer.assert_called_once()
                self.assertEqual(seen and len(seen), 1)
                writer.reset_mock()
                seen.clear()
                diagnostics.sys.excepthook(
                    KeyboardInterrupt, KeyboardInterrupt(), None
                )
                writer.assert_not_called()
                self.assertEqual(len(seen), 1)
        finally:
            diagnostics.sys.excepthook = old_hook


if __name__ == "__main__":
    unittest.main()
