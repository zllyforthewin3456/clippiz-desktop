from __future__ import annotations

import io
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
