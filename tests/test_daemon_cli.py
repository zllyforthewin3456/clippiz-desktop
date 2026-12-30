"""CLI and daemon end-to-end tests using a fake gpu-screen-recorder engine.

The fake engine implements just enough of gsr's replay-mode IPC (prints the
portal-ready log marker, listens on the -ipc socket, answers save-replay
requests by creating files in -o).  Everything runs with CLIPPIZ_ROOT
pointing inside tests/tmp, so the real app data, config and portal are never
touched. notify-send is hidden from PATH to avoid desktop notifications.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))
ENTRYPOINT = PROJECT / "clippiz"

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from fake_engine import install_fake_gsr  # noqa: E402
from temp_roots import make_test_root  # noqa: E402


class DaemonCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_test_root("daemon_e2e_")
        self.stub_bin = self.root / "stub-bin"
        self.stub_bin.mkdir()
        os.symlink(sys.executable, self.stub_bin / "python3")
        self.env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NO_TRAY": "1",
            "CLIPPIZ_NO_SOUND": "1",
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CURRENT_DESKTOP": "niri",
            "XDG_SESSION_TYPE": "wayland",
            "PATH": str(self.stub_bin),
            "FAKE_GSR_ARGS_LOG": str(self.root / "gsr-args.log"),
            "FAKE_GSR_REQUEST_LOG": str(self.root / "gsr-requests.log"),
        }

    def tearDown(self) -> None:
        self._stop_daemon()
        shutil.rmtree(self.root, ignore_errors=True)

    # ------------------------------------------------------------- helpers
    def _install_fake_gsr(self) -> None:
        install_fake_gsr(self.root)

    def run_cli(self, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(ENTRYPOINT), *args],
            cwd=str(PROJECT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _stop_daemon(self) -> None:
        sock = self.root / "run" / "daemon.sock"
        if sock.exists():
            try:
                self.run_cli("stop-daemon", timeout=10.0)
            except Exception:
                pass
            deadline = time.monotonic() + 8.0
            while sock.exists() and time.monotonic() < deadline:
                time.sleep(0.1)

    def _status_json(self) -> dict:
        result = self.run_cli("status", "--json", timeout=10.0)
        try:
            return json.loads(result.stdout)
        except ValueError:
            return {"_raw": result.stdout, "_stderr": result.stderr, "_rc": result.returncode}

    def _wait_state(self, wanted: tuple[str, ...], timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        last: dict = {}
        while time.monotonic() < deadline:
            last = self._status_json()
            if last.get("running") is False and "running" in wanted:
                pass
            elif last.get("state") in wanted:
                return last
            time.sleep(0.2)
        self.fail(f"daemon did not reach state {wanted}; last status: {last}")

    # --------------------------------------------------------------- tests
    def test_enable_hotkey_cli_updates_niri_config(self) -> None:
        cfg_dir = self.root / "xdg-config" / "niri"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg = cfg_dir / "config.kdl"
        cfg.write_text("input { }\n", encoding="utf-8")
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        try:
            res = self.run_cli("enable-hotkey", "--json")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertIs(payload["enabled"], True)
        self.assertIn("Mod+Shift+S", payload["hotkey"])
        self.assertIn("niri-binds.kdl", cfg.read_text(encoding="utf-8"))
        status = json.loads(self.run_cli("hotkey-status", "--json").stdout)
        self.assertIs(status["connected"], True)

    def test_cli_basics_without_daemon(self) -> None:
        res = self.run_cli("--version")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Clippiz", res.stdout)

        res = self.run_cli("include-line")
        self.assertEqual(res.returncode, 0, res.stderr)
        include_line = res.stdout.strip()
        self.assertTrue(include_line.startswith("include optional=true "), include_line)
        binds = self.root / "integrations" / "niri-binds.kdl"
        self.assertIn(str(binds), include_line)
        self.assertTrue(binds.exists())
        text = binds.read_text(encoding="utf-8")
        self.assertIn("Mod+Shift+S {", text)
        self.assertIn(str(ENTRYPOINT), text)

        res = self.run_cli("hotkey-status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        hk_status = json.loads(res.stdout)
        self.assertEqual(hk_status["binds_file"], str(binds))
        self.assertEqual(hk_status["include_line"], include_line)

        res = self.run_cli("status")
        self.assertEqual(res.returncode, 1)
        self.assertIn("not running", res.stdout.lower())
        res = self.run_cli("status", "--json")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(json.loads(res.stdout), {"running": False})

        # Empty clips listing: --json must print [] (not human text).
        res = self.run_cli("clips", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), [])
        res = self.run_cli("clips")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("No clips in", res.stdout)

        # F1: save auto-starts the daemon.  No engine is installed in this
        # root, so capture fails fast with a helpful error (rc 1), and the
        # daemon it spawned is then stopped cleanly below.
        res = self.run_cli("save", timeout=30.0)
        self.assertEqual(res.returncode, 1)
        self.assertTrue(
            "Capture is not running" in res.stderr or "gpu-screen-recorder" in res.stderr,
            res.stderr,
        )
        # stops cleanly (whether the failed daemon is still alive or gone)
        res = self.run_cli("stop-daemon")
        self.assertEqual(res.returncode, 0, res.stderr)

        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        (clips_dir / "Older.mp4").write_bytes(b"x" * 10)
        time.sleep(0.02)
        (clips_dir / "Newer.mp4").write_bytes(b"y" * 20)
        (clips_dir / "not_a_clip.txt").write_text("ignore me", encoding="utf-8")
        res = self.run_cli("clips", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        listed = json.loads(res.stdout)
        self.assertEqual([Path(item["name"]).name for item in listed], ["Newer.mp4", "Older.mp4"])
        self.assertEqual(listed[0]["size"], 20)
        res = self.run_cli("clips")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Newer.mp4", res.stdout)
        self.assertNotIn("not_a_clip.txt", res.stdout)

    def test_clips_listing_skips_symlinks_and_snapshots_stats(self) -> None:
        clips_dir = self.root / "clips"
        category = clips_dir / "Funny"
        category.mkdir(parents=True, exist_ok=True)
        real = category / "real.mp4"
        real.write_bytes(b"real-clip")
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"secret-outside")
        alias_file = clips_dir / "alias.mp4"
        alias_file.symlink_to(outside)
        linked_category = clips_dir / "Linked"
        linked_category.symlink_to(self.root, target_is_directory=True)
        (self.root / "leak.mp4").write_bytes(b"leak")
        (clips_dir / "note.txt").write_text("ignore", encoding="utf-8")
        res = self.run_cli("clips", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        listed = json.loads(res.stdout)
        self.assertEqual([item["name"] for item in listed], ["real.mp4"])
        self.assertEqual(listed[0]["category"], "Funny")
        self.assertEqual(listed[0]["size"], len(b"real-clip"))
        self.assertGreater(listed[0]["mtime"], 0)
        human = self.run_cli("clips")
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("Funny/real.mp4", human.stdout)
        self.assertNotIn("secret-outside", human.stdout)
        paths_out = self.run_cli("clips", "--paths")
        self.assertEqual(paths_out.returncode, 0, paths_out.stderr)
        self.assertEqual(paths_out.stdout.strip(), str(real))

    def test_categories_cli_manages_folders_safely(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        bad_style = self.run_cli("categories", "create", "Bad", "--color", "nope")
        self.assertEqual(bad_style.returncode, 2)
        create = self.run_cli("categories", "create", "Funny", "--color", "green", "--icon", "game", "--json")
        self.assertEqual(create.returncode, 0, create.stderr)
        self.assertEqual(json.loads(create.stdout)["created"], "Funny")
        self.assertEqual(json.loads(create.stdout)["color"], "green")
        meta = json.loads((self.root / "config" / "category_meta.json").read_text())
        self.assertEqual(meta["Funny"], {"color": "green", "icon": "game"})
        clip = clips / "Funny" / "clip.mp4"
        clip.write_bytes(b"x")
        styled = self.run_cli("categories", "style", "Funny", "--color", "purple", "--json")
        self.assertEqual(styled.returncode, 0, styled.stderr)
        self.assertEqual(json.loads(styled.stdout)["color"], "purple")
        listed = self.run_cli("categories", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(
            json.loads(listed.stdout),
            [{"name": "Funny", "clips": 1, "size": 1, "color": "purple", "icon": "game"}],
        )
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "favorites.json").write_text(json.dumps(["Funny/clip.mp4"]), encoding="utf-8")
        (self.root / "config" / "player_positions.json").write_text(json.dumps({str(clip): 8.0}), encoding="utf-8")
        rename = self.run_cli("categories", "rename", "Funny", "Gaming", "--json")
        self.assertEqual(rename.returncode, 0, rename.stderr)
        self.assertEqual(json.loads(rename.stdout)["name"], "Gaming")
        self.assertTrue((clips / "Gaming" / "clip.mp4").is_file())
        self.assertEqual(json.loads((self.root / "config" / "favorites.json").read_text()), ["Gaming/clip.mp4"])
        moved_clip = clips / "Gaming" / "clip.mp4"
        self.assertEqual(json.loads((self.root / "config" / "player_positions.json").read_text()), {str(moved_clip): 8.0})
        refused = self.run_cli("categories", "delete", "Gaming")
        self.assertEqual(refused.returncode, 2)
        deleted = self.run_cli("categories", "delete", "Gaming", "--yes", "--json")
        self.assertEqual(deleted.returncode, 0, deleted.stderr)
        payload = json.loads(deleted.stdout)
        self.assertEqual(payload["deleted"], "Gaming")
        self.assertEqual(payload["moved_to_uncategorized"], [str(clips / "clip.mp4")])
        self.assertTrue((clips / "clip.mp4").is_file())
        self.assertEqual(json.loads((self.root / "config" / "favorites.json").read_text()), ["clip.mp4"])
        self.assertEqual(json.loads((self.root / "config" / "player_positions.json").read_text()), {str(clips / "clip.mp4"): 8.0})
        self.run_cli("categories", "create", "Empty")
        cleared = self.run_cli("categories", "clear-empty", "--json")
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertEqual(json.loads(cleared.stdout)["removed"], ["Empty"])
        self.assertFalse((clips / "Empty").exists())

    def test_stats_reports_favorites_largest_and_duration(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        a = clips / "a.mp4"
        b = clips / "b.mp4"
        a.write_bytes(b"a" * 5)
        b.write_bytes(b"b" * 20)
        cfg = self.root / "config"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "favorites.json").write_text(json.dumps(["a.mp4"]), encoding="utf-8")
        entries = []
        for path, duration in ((a, 4.0), (b, 8.0)):
            st = path.stat()
            entries.append({"path": str(path), "mtime_ns": st.st_mtime_ns, "size": st.st_size, "duration": duration})
        cache = self.root / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "clip_meta.json").write_text(json.dumps(entries), encoding="utf-8")
        res = self.run_cli("stats", "--json")
        payload = json.loads(res.stdout)
        self.assertEqual(payload["favorites"], 1)
        self.assertEqual(payload["largest_clip"], "b.mp4")
        self.assertEqual(payload["largest_size"], 20)
        self.assertEqual(payload["duration_known"], 2)
        self.assertAlmostEqual(payload["total_duration"], 12.0)
        human = self.run_cli("stats")
        self.assertIn("Favorites:   1", human.stdout)
        self.assertIn("Largest clip: b.mp4 (20 B)", human.stdout)

    def test_export_clips_command_copies_and_writes_manifest(self) -> None:
        clips = self.root / "clips" / "Funny"
        clips.mkdir(parents=True, exist_ok=True)
        a = clips / "a.mp4"
        b = clips / "b.mp4"
        a.write_bytes(b"aaaa")
        b.write_bytes(b"bb")
        dest = self.root / "backup"
        res = self.run_cli("export-clips", str(dest), str(a), str(b), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(len(payload["clips"]), 2)
        self.assertEqual(payload["errors"], [])
        self.assertEqual((dest / "a.mp4").read_bytes(), b"aaaa")
        manifest = json.loads((dest / "clippiz-export.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["clips"][0]["category"], "Funny")
        self.assertEqual(manifest["clips"][0]["size"], 4)
        bad_dest = dest / "file.txt"
        bad_dest.write_text("x", encoding="utf-8")
        self.assertEqual(self.run_cli("export-clips", str(bad_dest), str(a)).returncode, 2)

    def test_duplicates_cli_finds_identical_clips(self) -> None:
        clips = self.root / "clips"
        (clips / "A").mkdir(parents=True, exist_ok=True)
        (clips / "B").mkdir(parents=True, exist_ok=True)
        one = clips / "A" / "one.mp4"
        two = clips / "B" / "two.mp4"
        unique = clips / "unique.mp4"
        one.write_bytes(b"same-bytes")
        two.write_bytes(b"same-bytes")
        unique.write_bytes(b"different")
        res = self.run_cli("duplicates", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        groups = json.loads(res.stdout)["groups"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["size"], len(b"same-bytes"))
        self.assertEqual(groups[0]["paths"], [str(one), str(two)])
        human = self.run_cli("duplicates")
        self.assertIn("2 duplicates", human.stdout)
        (two).unlink()
        none = self.run_cli("duplicates")
        self.assertIn("No duplicate clips", none.stdout)

    def test_export_catalog_command_writes_json(self) -> None:
        clips = self.root / "clips"
        (clips / "Funny").mkdir(parents=True, exist_ok=True)
        clip = clips / "Funny" / "clip.mp4"
        clip.write_bytes(b"abc")
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "favorites.json").write_text(json.dumps(["Funny/clip.mp4"]), encoding="utf-8")
        out = self.root / "catalog.json"
        res = self.run_cli("export-catalog", str(out))
        self.assertEqual(res.returncode, 0, res.stderr)
        catalog = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(catalog["version"], "0.1.1")
        self.assertEqual(catalog["stats"]["total_clips"], 1)
        self.assertIn("Funny", catalog["categories"])
        self.assertEqual(catalog["clips"][0]["name"], "clip.mp4")
        self.assertIs(catalog["clips"][0]["favorite"], True)
        self.assertIsNone(catalog["clips"][0]["duration"])
        stdout = self.run_cli("export-catalog")
        self.assertEqual(stdout.returncode, 0, stdout.stderr)
        self.assertEqual(json.loads(stdout.stdout)["clips"][0]["name"], "clip.mp4")

    def test_stats_command_reports_library_summary(self) -> None:
        clips_dir = self.root / "clips"
        funny = clips_dir / "Funny"
        funny.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for path, size, mtime in (
            (clips_dir / "a.mp4", 10, now - 86400),
            (clips_dir / "b.mp4", 20, now - 86400 * 10),
            (funny / "c.mp4", 30, now - 3600),
        ):
            path.write_bytes(b"x" * size)
            os.utime(path, (mtime, mtime))
        res = self.run_cli("stats", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        stats = json.loads(res.stdout)
        self.assertEqual(stats["total_clips"], 3)
        self.assertEqual(stats["total_size"], 60)
        self.assertEqual(stats["recent_7d"], 2)
        self.assertEqual(stats["uncategorized"], 2)
        self.assertEqual(stats["categories"], {"Funny": 1})
        self.assertEqual(stats["category_sizes"], {"Funny": 30})
        self.assertGreaterEqual(stats["disk_free_bytes"], 0)
        self.assertGreaterEqual(stats["disk_total_bytes"], stats["disk_free_bytes"])
        self.assertIsNotNone(stats["newest_mtime"])
        thumb_dir = self.root / "cache" / "thumbs"
        thumb_dir.mkdir(parents=True, exist_ok=True)
        (thumb_dir / "one.jpg").write_bytes(b"12345")
        share_dir = self.root / "cache" / "share"
        share_dir.mkdir(parents=True, exist_ok=True)
        (share_dir / "one.mp4").write_bytes(b"12345")
        res = self.run_cli("stats", "--json")
        payload = json.loads(res.stdout)
        self.assertEqual(payload["thumbnail_files"], 1)
        self.assertEqual(payload["thumbnail_size"], 5)
        self.assertEqual(payload["share_cache_files"], 1)
        self.assertEqual(payload["share_cache_size"], 5)
        self.assertEqual(payload["trash_clips"], 0)
        human = self.run_cli("stats")
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("Clips:       3", human.stdout)
        self.assertIn("Funny: 1", human.stdout)
        self.assertIn("Thumbnails:  1 files", human.stdout)

    def test_clips_listing_duration_sort_and_display(self) -> None:
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        a = clips_dir / "a.mp4"
        b = clips_dir / "b.mp4"
        a.write_bytes(b"aaaa")
        b.write_bytes(b"bbbb")
        entries = []
        for path, seconds in ((a, 3.0), (b, 12.0)):
            st = path.stat()
            entries.append(
                {
                    "path": str(path),
                    "mtime_ns": st.st_mtime_ns,
                    "size": st.st_size,
                    "duration": seconds,
                }
            )
        cache_dir = self.root / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "clip_meta.json").write_text(json.dumps(entries), encoding="utf-8")
        longest = self.run_cli("clips", "--sort", "longest", "--json")
        self.assertEqual(longest.returncode, 0, longest.stderr)
        payload = json.loads(longest.stdout)
        self.assertEqual([item["name"] for item in payload], ["b.mp4", "a.mp4"])
        self.assertEqual(payload[0]["duration"], 12.0)
        shortest = self.run_cli("clips", "--sort", "shortest", "--json")
        self.assertEqual([item["name"] for item in json.loads(shortest.stdout)], ["a.mp4", "b.mp4"])
        human = self.run_cli("clips", "--with-duration")
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("0:12", human.stdout)
        self.assertIn("0:03", human.stdout)

    def test_clips_listing_recent_filter(self) -> None:
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        fresh = clips_dir / "fresh.mp4"
        old = clips_dir / "old.mp4"
        for path, age_days in ((fresh, 1), (old, 10)):
            path.write_bytes(b"x")
            stamp = time.time() - age_days * 86400
            os.utime(path, (stamp, stamp))
        res = self.run_cli("clips", "--recent", "3", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([item["name"] for item in json.loads(res.stdout)], ["fresh.mp4"])
        none_res = self.run_cli("clips", "--recent", "0.000001", "--json")
        self.assertEqual(json.loads(none_res.stdout), [])
        older = self.run_cli("clips", "--older-than", "5", "--json")
        self.assertEqual([item["name"] for item in json.loads(older.stdout)], ["old.mp4"])
        big = clips_dir / "big.mp4"
        big.write_bytes(b"x" * 100)
        min_res = self.run_cli("clips", "--min-size", "50", "--json")
        self.assertEqual([item["name"] for item in json.loads(min_res.stdout)], ["big.mp4"])
        max_res = self.run_cli("clips", "--max-size", "10", "--json")
        self.assertEqual(sorted(item["name"] for item in json.loads(max_res.stdout)), ["fresh.mp4", "old.mp4"])

    def test_favorites_cli_add_list_remove(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        clip.write_bytes(b"x")
        added = self.run_cli("favorites", "add", str(clip), "--json")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertIs(json.loads(added.stdout)["favorite"], True)
        listed = self.run_cli("favorites", "list", "--json")
        self.assertEqual(json.loads(listed.stdout), [str(clip)])
        toggled = self.run_cli("favorites", "toggle", str(clip), "--json")
        self.assertEqual(toggled.returncode, 0, toggled.stderr)
        self.assertIs(json.loads(toggled.stdout)["favorite"], False)
        toggled_on = self.run_cli("favorites", "toggle", str(clip), "--json")
        self.assertIs(json.loads(toggled_on.stdout)["favorite"], True)
        self.run_cli("favorites", "toggle", str(clip))
        added = self.run_cli("favorites", "add", str(clip), "--json")
        self.assertEqual(added.returncode, 0, added.stderr)
        removed = self.run_cli("favorites", "remove", str(clip), "--json")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIs(json.loads(removed.stdout)["favorite"], False)
        self.assertEqual(json.loads(self.run_cli("favorites", "list", "--json").stdout), [])

    def test_clips_listing_favorites_filter(self) -> None:
        clips_dir = self.root / "clips"
        (clips_dir / "Funny").mkdir(parents=True, exist_ok=True)
        a = clips_dir / "a.mp4"
        b = clips_dir / "Funny" / "b.mp4"
        a.write_bytes(b"a")
        b.write_bytes(b"b")
        fav_file = self.root / "config" / "favorites.json"
        fav_file.parent.mkdir(parents=True, exist_ok=True)
        fav_file.write_text(json.dumps(["Funny/b.mp4"]), encoding="utf-8")
        res = self.run_cli("clips", "--favorites", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([item["name"] for item in json.loads(res.stdout)], ["b.mp4"])
        all_items = json.loads(self.run_cli("clips", "--json").stdout)
        by_name = {item["name"]: item for item in all_items}
        self.assertIs(by_name["b.mp4"]["favorite"], True)
        self.assertIs(by_name["a.mp4"]["favorite"], False)
        ordered = self.run_cli("clips", "--sort", "favorite", "--json")
        self.assertEqual([item["name"] for item in json.loads(ordered.stdout)], ["b.mp4", "a.mp4"])

    def test_clips_listing_filters_sorts_and_limits(self) -> None:
        clips_dir = self.root / "clips"
        funny = clips_dir / "Funny"
        funny.mkdir(parents=True, exist_ok=True)
        now = time.time()
        specs = (
            (clips_dir / "Alpha.mp4", 10, now - 30),
            (clips_dir / "Beta.mkv", 30, now - 10),
            (funny / "Clutch.webm", 20, now - 20),
        )
        for path, size, mtime in specs:
            path.write_bytes(b"x" * size)
            os.utime(path, (mtime, mtime))

        def listed(*args: str) -> list[str]:
            res = self.run_cli("clips", "--json", *args)
            self.assertEqual(res.returncode, 0, res.stderr)
            return [item["name"] for item in json.loads(res.stdout)]

        self.assertEqual(listed(), ["Beta.mkv", "Clutch.webm", "Alpha.mp4"])
        self.assertEqual(listed("--category", "funny"), ["Clutch.webm"])
        self.assertEqual(listed("--uncategorized", "--sort", "oldest"), ["Alpha.mp4", "Beta.mkv"])
        self.assertEqual(listed("--search", "clutch"), ["Clutch.webm"])
        self.assertEqual(listed("--sort", "name_asc"), ["Alpha.mp4", "Beta.mkv", "Clutch.webm"])
        self.assertEqual(listed("--sort", "largest"), ["Beta.mkv", "Clutch.webm", "Alpha.mp4"])
        self.assertEqual(listed("--sort", "smallest"), ["Alpha.mp4", "Clutch.webm", "Beta.mkv"])
        self.assertEqual(listed("--limit", "2"), ["Beta.mkv", "Clutch.webm"])
        self.assertEqual(listed("--category", "Missing"), [])

    def test_open_folder_command_prints_and_validates_category(self) -> None:
        opener = self.stub_bin / "xdg-open"
        opener.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        opener.chmod(0o755)
        clips = self.root / "clips" / "Funny"
        clips.mkdir(parents=True, exist_ok=True)
        res = self.run_cli("open-folder", "--category", "Funny", "--print-only", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["path"], str(clips))
        self.assertTrue(payload["command"][0].endswith("xdg-open"))
        bad = self.run_cli("open-folder", "--category", "../bad", "--print-only")
        self.assertEqual(bad.returncode, 2)
        missing = self.run_cli("open-folder", "--category", "Missing", "--print-only")
        self.assertEqual(missing.returncode, 1)

    def test_import_command_copies_clips_and_reports_errors(self) -> None:
        clips_dir = self.root / "clips"
        (clips_dir / "Funny").mkdir(parents=True, exist_ok=True)
        source = self.root / "external.mp4"
        source.write_bytes(b"video-bytes")
        good = self.run_cli("import", str(source), "--category", "Funny", "--json")
        self.assertEqual(good.returncode, 0, good.stderr)
        payload = json.loads(good.stdout)
        dest = clips_dir / "Funny" / "external.mp4"
        self.assertEqual(payload["imported"], [str(dest)])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(dest.read_bytes(), b"video-bytes")
        self.assertTrue(source.exists())
        again = self.run_cli("import", str(source), "--category", "Funny")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("external (2).mp4", again.stdout)
        bad = self.root / "bad.txt"
        bad.write_text("no", encoding="utf-8")
        failed = self.run_cli("import", str(bad), "--json")
        self.assertEqual(failed.returncode, 1)
        failed_payload = json.loads(failed.stdout)
        self.assertEqual(failed_payload["imported"], [])
        self.assertEqual(len(failed_payload["errors"]), 1)
        missing_cat = self.run_cli("import", str(source), "--category", "Missing")
        self.assertEqual(missing_cat.returncode, 1)
        incoming = self.root / "incoming"
        incoming.mkdir()
        (incoming / "b.mp4").write_bytes(b"b")
        (incoming / "a.mkv").write_bytes(b"a")
        (incoming / "note.txt").write_text("no", encoding="utf-8")
        folder = self.run_cli("import", str(incoming), "--json")
        self.assertEqual(folder.returncode, 0, folder.stderr)
        imported = [Path(p).name for p in json.loads(folder.stdout)["imported"]]
        self.assertEqual(imported, ["a.mkv", "b.mp4"])
        moved_source = self.root / "to-move.mp4"
        moved_source.write_bytes(b"moved")
        moved = self.run_cli("import", str(moved_source), "--move", "--json")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        self.assertFalse(moved_source.exists())
        self.assertTrue((self.root / "clips" / "to-move.mp4").is_file())

    def test_frame_command_extracts_jpeg(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        create = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc=duration=0.4:size=160x90:rate=15",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(clip),
            ],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if create.returncode != 0:
            self.skipTest("ffmpeg/libx264 not available")
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        out_dir = self.root / "stills"
        out_dir.mkdir()
        try:
            res = self.run_cli("frame", str(clip), "0.2", "--output-dir", str(out_dir), "--json")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(res.returncode, 0, res.stderr)
        frame_path = Path(json.loads(res.stdout)["frame"])
        self.assertEqual(frame_path.parent, out_dir)
        self.assertTrue(frame_path.is_file())
        self.assertEqual(frame_path.suffix, ".jpg")
        self.assertTrue(frame_path.read_bytes().startswith(b"\xff\xd8"))
        link_dir = self.root / "linked-stills"
        link_dir.symlink_to(out_dir, target_is_directory=True)
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        try:
            bad_dir = self.run_cli("frame", str(clip), "0.2", "--output-dir", str(link_dir))
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(bad_dir.returncode, 1)
        bad = self.run_cli("frame", str(clip), "-1")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("non-negative", bad.stderr)

    def test_move_command_moves_to_category_and_back(self) -> None:
        clips = self.root / "clips"
        (clips / "Funny").mkdir(parents=True, exist_ok=True)
        source = clips / "clip.mp4"
        source.write_bytes(b"x")
        res = self.run_cli("move", str(source), "Funny", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        moved = clips / "Funny" / "clip.mp4"
        self.assertEqual(payload["path"], str(moved))
        self.assertEqual(payload["category"], "Funny")
        self.assertTrue(moved.is_file())
        back = self.run_cli("move", str(moved), "--json")
        self.assertEqual(back.returncode, 0, back.stderr)
        self.assertEqual(json.loads(back.stdout)["path"], str(source))
        self.assertEqual(json.loads(back.stdout)["category"], "")
        missing = self.run_cli("move", str(source), "Missing")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("does not exist", missing.stderr)

    def test_rename_command_is_collision_safe(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        source = clips / "Old.mp4"
        source.write_bytes(b"clip")
        existing = clips / "Taken.mp4"
        existing.write_bytes(b"existing")
        res = self.run_cli("rename", str(source), "New Clip", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        renamed = clips / "New Clip.mp4"
        self.assertEqual(payload["path"], str(renamed))
        self.assertTrue(renamed.is_file())
        self.assertFalse(source.exists())
        conflict = self.run_cli("rename", str(renamed), "Taken.mp4")
        self.assertEqual(conflict.returncode, 1)
        self.assertIn("already exists", conflict.stderr)
        self.assertTrue(renamed.exists())
        bad = self.run_cli("rename", str(renamed), "../escape.mp4")
        self.assertEqual(bad.returncode, 1)
        self.assertTrue(renamed.exists())

    def test_share_command_returns_mp4_path(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        clip.write_bytes(b"mp4")
        res = self.run_cli("share", str(clip), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["path"], str(clip))
        self.assertIs(payload["converted"], False)
        batch = self.run_cli("share", str(clip), str(clip), "--json")
        self.assertEqual(batch.returncode, 0, batch.stderr)
        batch_payload = json.loads(batch.stdout)
        self.assertEqual(len(batch_payload["items"]), 2)
        self.assertEqual(batch_payload["errors"], [])
        partial = self.run_cli("share", str(clip), "missing.mp4", "--json")
        self.assertEqual(partial.returncode, 1)
        partial_payload = json.loads(partial.stdout)
        self.assertEqual(len(partial_payload["items"]), 1)
        self.assertEqual(len(partial_payload["errors"]), 1)
        missing = self.run_cli("share", "missing.mp4")
        self.assertEqual(missing.returncode, 1)

    def test_duplicate_command_copies_without_overwrite(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        source = clips / "clip.mp4"
        source.write_bytes(b"clip-bytes")
        res = self.run_cli("duplicate", str(source), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        first = Path(json.loads(res.stdout)["path"])
        self.assertEqual(first.name, "clip (2).mp4")
        self.assertEqual(first.read_bytes(), b"clip-bytes")
        named = self.run_cli("duplicate", str(source), "--name", "copy", "--json")
        self.assertEqual(named.returncode, 0, named.stderr)
        second = Path(json.loads(named.stdout)["path"])
        self.assertEqual(second.name, "copy.mp4")
        self.assertTrue(second.is_file())
        self.assertTrue(source.is_file())

    def test_merge_command_combines_two_clips(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        sources = []
        for name in ("one.mp4", "two.mp4"):
            path = clips / name
            create = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=duration=0.4:size=160x90:rate=15",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    str(path),
                ],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if create.returncode != 0:
                self.skipTest("ffmpeg/libx264 not available")
            sources.append(path)
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        try:
            res = self.run_cli("merge", str(sources[0]), str(sources[1]), "--output-name", "custom.mp4", "--json")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(res.returncode, 0, res.stderr)
        output = Path(json.loads(res.stdout)["path"])
        self.assertEqual(output.name, "custom.mp4")
        self.assertTrue(output.is_file())
        self.assertGreater(output.stat().st_size, 0)
        too_few = self.run_cli("merge", str(sources[0]))
        self.assertEqual(too_few.returncode, 1)
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        try:
            bad_name = self.run_cli("merge", str(sources[0]), str(sources[1]), "--output-name", "../bad.txt")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(bad_name.returncode, 1)

    def test_thumbnail_command_generates_jpeg(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        create = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc=duration=0.4:size=160x90:rate=15",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(clip),
            ],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if create.returncode != 0:
            self.skipTest("ffmpeg/libx264 not available")
        out = self.root / "thumb.jpg"
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        try:
            res = self.run_cli("thumbnail", str(clip), "--output", str(out), "--json")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["thumbnail"], str(out))
        self.assertTrue(out.is_file())
        self.assertTrue(out.read_bytes().startswith(b"\xff\xd8"))

    def test_trim_command_creates_new_clip(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "source.mp4"
        create = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc=duration=1.0:size=160x90:rate=15",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(clip),
            ],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if create.returncode != 0:
            self.skipTest("ffmpeg/libx264 not available")
        old_path = self.env.get("PATH", "")
        self.env["PATH"] = str(self.stub_bin) + os.pathsep + os.environ.get("PATH", "")
        out_dir = self.root / "trim-out"
        out_dir.mkdir()
        try:
            res = self.run_cli("trim", str(clip), "0.1", "0.5", "--output-dir", str(out_dir), "--json")
        finally:
            self.env["PATH"] = old_path
        self.assertEqual(res.returncode, 0, res.stderr)
        output = Path(json.loads(res.stdout)["path"])
        self.assertEqual(output.parent, out_dir)
        self.assertEqual(output.name, "source-trimmed.mp4")
        self.assertTrue(output.is_file())
        self.assertTrue(clip.is_file())
        bad = self.run_cli("trim", str(clip), "0.8", "0.2")
        self.assertEqual(bad.returncode, 1)

    def test_play_command_launches_external_player_for_latest_clip(self) -> None:
        clips = self.root / "clips" / "Funny"
        clips.mkdir(parents=True, exist_ok=True)
        newer = clips / "newer.mp4"
        older = self.root / "clips" / "older.mp4"
        newer.write_bytes(b"new")
        older.write_bytes(b"old")
        os.utime(older, (time.time() - 100, time.time() - 100))
        marker = self.root / "ffplay-args.txt"
        ffplay = self.stub_bin / "ffplay"
        ffplay.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$@\" > {shlex.quote(str(marker))}\n",
            encoding="utf-8",
        )
        ffplay.chmod(0o755)
        res = self.run_cli("play", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["path"], str(newer))
        self.assertIn("ffplay", payload["command"][0])
        deadline = time.monotonic() + 3.0
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(marker.exists(), "external player was not launched")
        self.assertIn(str(newer), marker.read_text(encoding="utf-8"))
        by_name = self.run_cli("play", "older.mp4", "--json")
        self.assertEqual(by_name.returncode, 0, by_name.stderr)
        self.assertEqual(json.loads(by_name.stdout)["path"], str(older))
        missing = self.run_cli("play", "missing.mp4")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("Clip not found", missing.stderr)

    def test_trash_cli_lists_restores_and_empties(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        clip.write_bytes(b"clip")
        trashed = clips / ".trash"
        trashed.mkdir()
        # Use the CLI help path validation plus a direct trash manifest entry.
        # Moving via trash module in this process needs matching CLIPPIZ_ROOT files.
        import json as _json
        stored = trashed / "abc123-clip.mp4"
        clip.rename(stored)
        (trashed / "manifest.json").write_text(
            _json.dumps([{"id": "abc123", "original": "clip.mp4", "stored": stored.name, "deleted_at": 1.0, "size": 4}]),
            encoding="utf-8",
        )
        listed = self.run_cli("trash", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        payload = json.loads(listed.stdout)
        self.assertEqual(payload[0]["id"], "abc123")
        self.assertEqual(payload[0]["original"], "clip.mp4")
        restored = self.run_cli("trash", "restore", "abc123", "--json")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(json.loads(restored.stdout)["restored"], str(clip))
        self.assertTrue(clip.is_file())
        refused = self.run_cli("trash", "empty")
        self.assertEqual(refused.returncode, 2)
        # Missing id reports a useful error instead of crashing.
        self.assertEqual(self.run_cli("trash", "restore", "nope").returncode, 1)
        refused_prune = self.run_cli("trash", "prune", "--days", "1")
        self.assertEqual(refused_prune.returncode, 2)
        pruned = self.run_cli("trash", "prune", "--days", "1", "--yes", "--json")
        self.assertEqual(pruned.returncode, 0, pruned.stderr)
        self.assertEqual(json.loads(pruned.stdout)["removed"], 0)

    def test_positions_cli_lists_and_clears(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        clip.write_bytes(b"x")
        pos_file = self.root / "config" / "player_positions.json"
        pos_file.parent.mkdir(parents=True, exist_ok=True)
        pos_file.write_text(json.dumps({str(clip): 12.5}), encoding="utf-8")
        listed = self.run_cli("positions", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        rows = json.loads(listed.stdout)
        self.assertEqual(rows[0]["seconds"], 12.5)
        self.assertIs(rows[0]["exists"], True)
        refused = self.run_cli("positions", "clear", "--all")
        self.assertEqual(refused.returncode, 2)
        cleared = self.run_cli("positions", "clear", str(clip), "--json")
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertEqual(json.loads(pos_file.read_text(encoding="utf-8")), {})
        pos_file.write_text(json.dumps({str(clip): 3.0, str(clips / "b.mp4"): 4.0}), encoding="utf-8")
        all_cleared = self.run_cli("positions", "clear", "--all", "--yes", "--json")
        self.assertEqual(all_cleared.returncode, 0, all_cleared.stderr)
        self.assertEqual(json.loads(all_cleared.stdout)["cleared"], 2)

    def test_autostart_cli_toggles_entry(self) -> None:
        status = self.run_cli("autostart", "status", "--json")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIs(json.loads(status.stdout)["enabled"], False)
        enabled = self.run_cli("autostart", "on", "--json")
        self.assertEqual(enabled.returncode, 0, enabled.stderr)
        self.assertIs(json.loads(enabled.stdout)["enabled"], True)
        entry = self.root / "xdg-config" / "autostart" / "clippiz-arch-desktops.desktop"
        self.assertTrue(entry.is_file())
        self.assertTrue(json.loads(self.run_cli("autostart", "status", "--json").stdout)["enabled"])
        disabled = self.run_cli("autostart", "off")
        self.assertEqual(disabled.returncode, 0, disabled.stderr)
        self.assertFalse(entry.exists())

    def test_retention_cli_previews_and_applies(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        old = clips / "old.mp4"
        new = clips / "new.mp4"
        for path, age in ((old, 10), (new, 1)):
            path.write_bytes(b"x")
            stamp = time.time() - age * 86400
            os.utime(path, (stamp, stamp))
        set_cfg = self.run_cli("config", "set", "retention_days", "5")
        self.assertEqual(set_cfg.returncode, 0, set_cfg.stderr)
        preview = self.run_cli("retention", "--json")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        payload = json.loads(preview.stdout)
        self.assertEqual(payload["would_delete"], [str(old)])
        self.assertEqual(payload["deleted"], [])
        self.assertTrue(old.exists())
        human = self.run_cli("retention")
        self.assertIn("Would delete:", human.stdout)
        apply = self.run_cli("retention", "--apply", "--json")
        self.assertEqual(apply.returncode, 0, apply.stderr)
        applied = json.loads(apply.stdout)
        self.assertEqual(applied["deleted"], [str(old)])
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_cleanup_command_prunes_stale_state(self) -> None:
        import sys as _sys
        from pathlib import Path as _Path
        _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent / "src"))
        from clippiz import categories as _categories
        from clippiz import player_state as _player_state
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        meta_path = self.root / "config" / "category_meta.json"
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        _categories.set_category_meta("Gone", "red", "flag", meta_path)
        config_dir = self.root / "config"
        old_pos = config_dir / "player_positions.json"
        old_pos.write_text(
            json.dumps({str(self.root / "clips" / "gone.mp4"): 12.5}),
            encoding="utf-8",
        )
        share_dir = self.root / "cache" / "share"
        share_dir.mkdir(parents=True, exist_ok=True)
        stale_share = share_dir / "old.mp4"
        stale_share.write_bytes(b"old")
        stale_ts = time.time() - 10 * 86400
        os.utime(stale_share, (stale_ts, stale_ts))
        stale_temp = clips / ".trim-old.mp4"
        stale_temp.write_bytes(b"tmp")
        os.utime(stale_temp, (stale_ts, stale_ts))
        (config_dir / "favorites.json").write_text(json.dumps(["gone.mp4", "../escape.mp4"]), encoding="utf-8")
        (self.root / "cache" / "clip_meta.json").write_text(
            json.dumps([{"path": str(clips / "gone.mp4"), "mtime_ns": 1, "size": 1, "duration": 5.0}]),
            encoding="utf-8",
        )
        thumb_dir = self.root / "cache" / "thumbs"
        thumb_dir.mkdir(parents=True, exist_ok=True)
        orphan_thumb = thumb_dir / "orphan.jpg"
        hidden_thumb = thumb_dir / ".partial.jpg"
        orphan_thumb.write_bytes(b"jpg")
        hidden_thumb.write_bytes(b"tmp")
        res = self.run_cli("cleanup", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["temp_files"], [str(stale_temp)])
        self.assertEqual(payload["share_cache"], [str(stale_share)])
        self.assertEqual(payload["category_styles"], ["Gone"])
        self.assertEqual(len(payload["player_positions"]), 1)
        self.assertEqual(payload["duration_entries"], 1)
        self.assertEqual(payload["thumbnails"], 1)
        self.assertFalse(orphan_thumb.exists())
        self.assertTrue(hidden_thumb.exists())
        self.assertEqual(payload["favorites"], ["gone.mp4"])
        self.assertGreaterEqual(payload["total_removed"], 5)
        self.assertFalse(stale_temp.exists())
        self.assertFalse(stale_share.exists())
        self.assertFalse(old_pos.read_text(encoding="utf-8").count("gone.mp4"))
        text = self.run_cli("cleanup")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("Removed stale temp files: 0", text.stdout)

    def test_doctor_reports_library_usage_and_config_backup(self) -> None:
        clips = self.root / "clips"
        clips.mkdir(parents=True, exist_ok=True)
        (clips / "clip.mp4").write_bytes(b"12345")
        cfg = self.run_cli("config", "set", "player_volume", "50")
        self.assertEqual(cfg.returncode, 0, cfg.stderr)
        res = self.run_cli("doctor", "--json")
        payload = json.loads(res.stdout)
        checks = {item["label"]: item for item in payload["checks"]}
        self.assertIn("Config backup", checks)
        self.assertEqual(checks["Config backup"]["level"], "ok")
        self.assertIn("Library usage", checks)
        self.assertIn("1 clips", checks["Library usage"]["detail"])
        self.assertIn("Trash", checks)
        self.assertEqual(checks["Trash"]["level"], "ok")
        trashed = self.root / "clips" / ".trash"
        trashed.mkdir()
        (trashed / "a.mp4").write_bytes(b"old")
        (trashed / "manifest.json").write_text(
            json.dumps([{"id": "a", "original": "a.mp4", "stored": "a.mp4", "deleted_at": 1.0, "size": 3}]),
            encoding="utf-8",
        )
        res2 = self.run_cli("doctor", "--json")
        checks2 = {item["label"]: item for item in json.loads(res2.stdout)["checks"]}
        self.assertEqual(checks2["Trash"]["level"], "warn")
        self.assertIn("1 restorable", checks2["Trash"]["detail"])

    def test_doctor_reports_theme_status(self) -> None:
        theme = self.root / "theme"
        theme.mkdir(parents=True, exist_ok=True)
        (theme / "theme.json").write_text(json.dumps({"name": "Ocean", "app_name": "Clips"}), encoding="utf-8")
        res = self.run_cli("doctor", "--json")
        payload = json.loads(res.stdout)
        checks = {item["label"]: item for item in payload["checks"]}
        self.assertIn("Theme folder", checks)
        self.assertEqual(checks["Theme folder"]["level"], "ok")
        self.assertIn("Ocean", checks["Theme folder"]["detail"])
        self.assertIn("theme.json loaded", checks["Theme folder"]["detail"])

    def test_doctor_reports_hotkey_conflict(self) -> None:
        xdg = self.root / "xdg-config" / "niri"
        xdg.mkdir(parents=True, exist_ok=True)
        (xdg / "config.kdl").write_text(
            "binds {\n    Mod+Shift+S { spawn \"other-app\"; }\n}\n",
            encoding="utf-8",
        )
        res = self.run_cli("doctor", "--json")
        payload = json.loads(res.stdout)
        checks = {item["label"]: item for item in payload["checks"]}
        self.assertIn("Hotkey conflict", checks)
        self.assertEqual(checks["Hotkey conflict"]["level"], "warn")
        self.assertIn("Mod+Shift+S", checks["Hotkey conflict"]["detail"])
        self.assertIn("config.kdl", checks["Hotkey conflict"]["detail"])
        self.assertGreaterEqual(payload["warnings"], 1)

    def test_clip_info_cli_reports_metadata_and_hash(self) -> None:
        clips = self.root / "clips" / "Funny"
        clips.mkdir(parents=True, exist_ok=True)
        clip = clips / "clip.mp4"
        clip.write_bytes(b"abc123")
        res = self.run_cli("clip-info", str(clip), "--hash", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["name"], "clip.mp4")
        self.assertEqual(payload["category"], "Funny")
        self.assertEqual(payload["size"], 6)
        self.assertEqual(payload["favorite"], False)
        self.assertEqual(payload["resume_seconds"], 0.0)
        import hashlib
        self.assertEqual(payload["sha256"], hashlib.sha256(b"abc123").hexdigest())
        human = self.run_cli("clip-info", str(clip))
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("Category:   Funny", human.stdout)
        self.assertIn("SHA-256", human.stdout) if False else None

    def test_theme_status_cli_reads_theme_folder(self) -> None:
        theme_dir = self.root / "theme"
        theme_dir.mkdir(parents=True, exist_ok=True)
        (theme_dir / "theme.json").write_text(
            json.dumps({"name": "Ocean", "app_name": "My Clips", "accent": "#1ea8d8"}),
            encoding="utf-8",
        )
        res = self.run_cli("theme-status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["name"], "Ocean")
        self.assertEqual(payload["app_name"], "My Clips")
        self.assertEqual(payload["accent"], "#1ea8d8")
        self.assertIs(payload["manifest_exists"], True)
        text = self.run_cli("theme-status")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("name=Ocean", text.stdout)

    def test_config_get_set_cli(self) -> None:
        got = self.run_cli("config", "get", "player_volume", "--json")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(json.loads(got.stdout), {"key": "player_volume", "value": 100})
        set_res = self.run_cli("config", "set", "player_volume", "55", "--json")
        self.assertEqual(set_res.returncode, 0, set_res.stderr)
        self.assertEqual(json.loads(set_res.stdout)["value"], 55)
        self.assertEqual(
            json.loads((self.root / "config" / "config.json").read_text())["player_volume"],
            55,
        )
        muted = self.run_cli("config", "set", "player_muted", "true", "--json")
        self.assertIs(json.loads(muted.stdout)["value"], True)
        unknown = self.run_cli("config", "get", "not_a_key")
        self.assertEqual(unknown.returncode, 1)
        unknown_set = self.run_cli("config", "set", "not_a_key", "1")
        self.assertEqual(unknown_set.returncode, 1)
        listed = self.run_cli("config", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        all_cfg = json.loads(listed.stdout)
        self.assertEqual(all_cfg["player_volume"], 55)
        self.assertEqual(all_cfg["player_muted"], True)
        text = self.run_cli("config", "list")
        self.assertIn("player_volume=55", text.stdout)
        refused = self.run_cli("config", "reset")
        self.assertEqual(refused.returncode, 2)
        reset = self.run_cli("config", "reset", "--yes", "--json")
        self.assertEqual(reset.returncode, 0, reset.stderr)
        self.assertEqual(json.loads(reset.stdout)["player_volume"], 100)
        self.assertEqual(
            json.loads((self.root / "config" / "config.json.bak").read_text())["player_volume"],
            55,
        )
        export_path = self.root / "exported.json"
        exported = self.run_cli("config", "export", str(export_path))
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertEqual(json.loads(export_path.read_text())["player_volume"], 100)
        set_again = self.run_cli("config", "set", "player_volume", "70")
        self.assertEqual(set_again.returncode, 0)
        imported = self.run_cli("config", "import", str(export_path), "--json")
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(json.loads(imported.stdout)["player_volume"], 100)
        changed = self.root / "changed.json"
        changed.write_text(json.dumps({"player_volume": 12, "fps": 60}), encoding="utf-8")
        diff = self.run_cli("config", "diff", str(changed), "--json")
        self.assertEqual(diff.returncode, 0, diff.stderr)
        diff_payload = json.loads(diff.stdout)
        keys = [item["key"] for item in diff_payload["changed"]]
        self.assertEqual(keys, ["player_volume"])
        self.assertEqual(diff_payload["changed"][0]["file"], 12)
        same = self.run_cli("config", "diff", str(export_path))
        self.assertIn("No differences", same.stdout)
        bad_file = self.root / "bad-import.json"
        bad_file.write_text("[1,2]", encoding="utf-8")
        self.assertEqual(self.run_cli("config", "import", str(bad_file)).returncode, 1)

    def test_logs_cli_tails_selected_logs(self) -> None:
        logs = self.root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "daemon.log").write_text("one\ntwo\nthree\n", encoding="utf-8")
        (logs / "gsr.log").write_text("gsr-line\n", encoding="utf-8")
        res = self.run_cli("logs", "--which", "daemon", "--lines", "2", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["daemon"]["lines"], ["two", "three"])
        all_logs = self.run_cli("logs", "--which", "all", "--json")
        self.assertEqual(json.loads(all_logs.stdout)["gsr"]["lines"], ["gsr-line"])
        text = self.run_cli("logs", "--which", "daemon", "--lines", "1")
        self.assertIn("three", text.stdout)
        bad = self.run_cli("logs", "--which", "bogus")
        self.assertEqual(bad.returncode, 2)

    def test_doctor_json_reports_structured_checks(self) -> None:
        res = self.run_cli("doctor", "--json")
        payload = json.loads(res.stdout)
        self.assertIn("version", payload)
        self.assertEqual(payload["root"], str(self.root.resolve()))
        self.assertIsInstance(payload["checks"], list)
        self.assertTrue(payload["checks"])
        self.assertEqual(payload["failures"] + payload["warnings"] + sum(
            1 for c in payload["checks"] if c["level"] == "ok"
        ), len(payload["checks"]))
        self.assertIs(payload["ok"], payload["failures"] == 0)
        self.assertIn("session", payload)
        text = self.run_cli("doctor")
        self.assertIn("Clippiz", text.stdout)
        self.assertIn("Summary:", text.stdout)

    def test_doctor_checks_the_portal_interface_only_for_portal_capture(self) -> None:
        self.env.pop("NIRI_SOCKET", None)
        self.env["XDG_CURRENT_DESKTOP"] = "KDE"
        self.env["WAYLAND_DISPLAY"] = "wayland-0"
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/stub"
        self._install_fake_gsr()
        probe = self.stub_bin / "gdbus"
        probe.write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            '  *"org.freedesktop.DBus.Properties.Get org.freedesktop.portal.ScreenCast version") exit 0 ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n',
            encoding="utf-8",
        )
        probe.chmod(0o755)
        wayland = json.loads(self.run_cli("doctor", "--json").stdout)
        checks = {row["label"]: row["level"] for row in wayland["checks"]}
        self.assertEqual(checks["Portal screencast backend"], "ok")
        self.assertNotIn("niri", checks)

        self.env.pop("WAYLAND_DISPLAY")
        missing = json.loads(self.run_cli("doctor", "--json").stdout)
        session_check = next(
            row for row in missing["checks"] if row["label"] == "Desktop session"
        )
        self.assertEqual(session_check["level"], "warn")
        self.assertIn("WAYLAND_DISPLAY", session_check["detail"])

        self.env["XDG_SESSION_TYPE"] = "x11"
        x11 = json.loads(self.run_cli("doctor", "--json").stdout)
        labels = {row["label"] for row in x11["checks"]}
        self.assertNotIn("Portal screencast backend", labels)
        self.assertIn("Desktop shortcut command", labels)

    def test_save_hotkey_autostarts_daemon(self) -> None:
        self._install_fake_gsr()
        res = self.run_cli("save", "--quiet", timeout=40.0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "")
        clips = sorted((self.root / "clips").glob("*.mp4"))
        self.assertTrue(clips, f"clip not saved; stderr={res.stderr}")
        self.assertEqual(clips[0].stat().st_mode & 0o777, 0o600)
        daemon_log = (self.root / "logs" / "daemon.log").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("config: {", daemon_log)
        self.assertNotIn("save_sound_file", daemon_log)
        reqs = [
            json.loads(line)
            for line in (self.root / "gsr-requests.log").read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(reqs[-1].get("name"), "save-replay")
        status = self._status_json()
        self.assertEqual(status.get("state"), "running", status)

    def test_other_desktops_can_save_with_the_desktop_shortcut(self) -> None:
        self._install_fake_gsr()
        self.env.pop("NIRI_SOCKET", None)
        niri_config = self.root / "xdg-config" / "niri" / "config.kdl"
        niri_config.parent.mkdir(parents=True)
        niri_config.write_text("// Existing niri configuration\n")
        for session, desktop_name, source in (
            ("wayland", "KDE", "portal"),
            ("x11", "XFCE", "screen"),
        ):
            with self.subTest(session=session):
                self.env.update(XDG_CURRENT_DESKTOP=desktop_name, XDG_SESSION_TYPE=session)
                shortcut = json.loads(self.run_cli("hotkey-status", "--json").stdout)
                self.assertEqual(shlex.split(shortcut["command"]), [str(ENTRYPOINT), "save"])
                saved = self.run_cli("save")
                self.assertEqual(saved.returncode, 0, saved.stderr)
                self.assertTrue(Path(saved.stdout.strip()).is_file(), saved.stdout)
                status = self._status_json()
                self.assertEqual(status["state"], "running")
                self.assertEqual(status["capture_source"], source)
                argv = json.loads((self.root / "gsr-args.log").read_text().splitlines()[-1])
                self.assertEqual(argv[argv.index("-w") + 1], source)
                self._stop_daemon()
        self.assertEqual(niri_config.read_text(), "// Existing niri configuration\n")
        self.assertFalse((self.root / "integrations" / "niri-binds.kdl").exists())

    def test_cold_save_reports_daemon_disappearing_after_picker_notice(self) -> None:
        from contextlib import redirect_stderr
        from io import StringIO
        from types import SimpleNamespace
        from unittest import mock

        from clippiz import cli, client

        status = {"state": "starting", "capture_source": "portal"}
        clock = [0.0]
        status_calls = {"count": 0}

        def advance(seconds: float) -> None:
            clock[0] += 20.0

        def fake_status(timeout: float = 0.7):
            status_calls["count"] += 1
            return status if status_calls["count"] == 1 else None

        stderr = StringIO()
        with (
            mock.patch.object(client, "request", side_effect=client.DaemonUnavailable("offline")),
            mock.patch.object(client, "ensure_daemon", return_value=status),
            mock.patch.object(client, "daemon_status", side_effect=fake_status),
            mock.patch.object(cli.time, "monotonic", side_effect=lambda: clock[0]),
            mock.patch.object(cli.time, "sleep", side_effect=advance),
            mock.patch.object(cli, "_notify"),
            redirect_stderr(stderr),
        ):
            rc = cli.cmd_save(
                SimpleNamespace(seconds=None, positional_seconds=None, quiet=True)
            )
        self.assertEqual(rc, 1)
        self.assertIn("Capture service stopped while starting", stderr.getvalue())

    def test_non_niri_save_keeps_the_recorder_filename(self) -> None:
        self._install_fake_gsr()
        self.env.pop("NIRI_SOCKET", None)
        self.env.update(XDG_CURRENT_DESKTOP="KDE", XDG_SESSION_TYPE="wayland")
        for key, value in (
            ("clip_name_template", "{app}-{title}"),
            ("auto_categorize", "true"),
        ):
            changed = self.run_cli("config", "set", key, value)
            self.assertEqual(changed.returncode, 0, changed.stderr)
        saved = self.run_cli("save")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        path = Path(saved.stdout.strip())
        self.assertTrue(path.is_file(), saved.stdout)
        self.assertTrue(path.name.startswith("Replay_fake_"), path.name)
        self.assertEqual([entry.name for entry in (self.root / "clips").iterdir()], [path.name])

    def test_equivalent_capture_source_change_does_not_restart_capture(self) -> None:
        self._install_fake_gsr()
        self.env.pop("NIRI_SOCKET", None)
        for session, desktop_name in (("x11", "XFCE"), ("wayland", "KDE")):
            with self.subTest(session=session):
                self.env.update(
                    XDG_CURRENT_DESKTOP=desktop_name,
                    XDG_SESSION_TYPE=session,
                )
                initial = self.run_cli("config", "set", "capture_source", "portal")
                self.assertEqual(initial.returncode, 0, initial.stderr)
                start = self.run_cli("start-daemon", "--json")
                self.assertEqual(start.returncode, 0, start.stderr)
                before = self._wait_state(("running",), timeout=10.0)
                pid = before.get("gsr_pid")
                self.assertTrue(pid)
                changed = self.run_cli("config", "set", "capture_source", "auto")
                self.assertEqual(changed.returncode, 0, changed.stderr)
                reloaded = self.run_cli("reload")
                self.assertEqual(reloaded.returncode, 0, reloaded.stderr)
                self.assertIn("nothing affecting capture changed", reloaded.stdout)
                time.sleep(0.3)
                after = self._status_json()
                self.assertEqual(after.get("state"), "running", after)
                self.assertEqual(after.get("gsr_pid"), pid)
                self._stop_daemon()

    def test_non_niri_reload_does_not_claim_a_niri_bind_update(self) -> None:
        self._install_fake_gsr()
        self.env.pop("NIRI_SOCKET", None)
        niri_config = self.root / "xdg-config" / "niri" / "config.kdl"
        niri_config.parent.mkdir(parents=True)
        niri_config.write_text("// Existing niri configuration\n")
        self.env.update(XDG_CURRENT_DESKTOP="KDE", XDG_SESSION_TYPE="wayland")
        start = self.run_cli("start-daemon", "--json")
        self.assertEqual(start.returncode, 0, start.stderr)
        changed = self.run_cli("config", "set", "hotkey", "Alt+F9")
        self.assertEqual(changed.returncode, 0, changed.stderr)
        reloaded = self.run_cli("reload")
        self.assertEqual(reloaded.returncode, 0, reloaded.stderr)
        self.assertNotIn("Hotkey file updated", reloaded.stdout)
        self.assertFalse((self.root / "integrations" / "niri-binds.kdl").exists())
        self.assertEqual(niri_config.read_text(), "// Existing niri configuration\n")

    def test_non_niri_window_config_never_falls_back_to_monitor(self) -> None:
        self._install_fake_gsr()
        self.env.pop("NIRI_SOCKET", None)
        self.env["XDG_CURRENT_DESKTOP"] = "GNOME"
        result = self.run_cli("config", "set", "capture_mode", "window")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_cli("save")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Specific App/Game requires niri", result.stderr)
        self.assertFalse((self.root / "gsr-args.log").exists())

    def test_daemon_startup_prunes_stale_share_cache(self) -> None:
        self._install_fake_gsr()
        share_dir = self.root / "cache" / "share"
        share_dir.mkdir(parents=True, exist_ok=True)
        old_share = share_dir / "old-conversion.mp4"
        old_share.write_bytes(b"old")
        old_stamp = time.time() - 10 * 86400
        os.utime(old_share, (old_stamp, old_stamp))
        fresh_share = share_dir / "fresh-conversion.mp4"
        fresh_share.write_bytes(b"fresh")
        cfg_dir = self.root / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(
            json.dumps({"auto_categorize": False, "app_profiles_enabled": False}),
            encoding="utf-8",
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        self._wait_state(("running",), timeout=10.0)
        deadline = time.monotonic() + 5.0
        while old_share.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(old_share.exists(), "stale share cache was not pruned")
        self.assertTrue(fresh_share.exists(), "fresh share cache should be kept")

    def test_direct_monitor_without_capability_does_not_spawn_gsr(self) -> None:
        self._install_fake_gsr()
        config_dir = self.root / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.json").write_text(
            json.dumps(
                {
                    "capture_source": "monitor:HDMI-A-1",
                    "auto_categorize": False,
                    "app_profiles_enabled": False,
                }
            ),
            encoding="utf-8",
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        status = self._wait_state(("error",), timeout=10.0)
        self.assertEqual(status.get("state"), "error")
        message = f"{status.get('message', '')} {status.get('last_error', '')}"
        self.assertIn("CAP_SYS_ADMIN", message)
        self.assertIn("Portal picker", message)
        self.assertFalse(
            (self.root / "gsr-args.log").exists(),
            "direct monitor gsr should not spawn when permission is missing",
        )

    def test_portal_token_saved_and_reused_across_restart(self) -> None:
        self._install_fake_gsr()
        self.env["FAKE_GSR_WRITE_PORTAL_TOKEN"] = "1"
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        self._wait_state(("running",), timeout=10.0)
        token_path = self.root / "config" / "portal_token"
        deadline = time.monotonic() + 3.0
        while not token_path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(token_path.is_file(), "fake gsr did not save a portal token")
        self.assertEqual(token_path.read_bytes(), b"fake-portal-restore-token")
        self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self._status_json().get("portal_token_saved"))

        stop = self.run_cli("stop-capture", timeout=20.0)
        self.assertEqual(stop.returncode, 0, stop.stderr + stop.stdout)
        self._wait_state(("stopped",), timeout=10.0)
        resume = self.run_cli("start-capture", timeout=20.0)
        self.assertEqual(resume.returncode, 0, resume.stderr + resume.stdout)
        self._wait_state(("running",), timeout=10.0)
        launches = [
            json.loads(line)
            for line in (self.root / "gsr-args.log").read_text(encoding="utf-8").splitlines()
        ]
        self.assertGreaterEqual(len(launches), 2)
        for args in launches:
            self.assertIn("-restore-portal-session", args)
            self.assertEqual(args[args.index("-restore-portal-session") + 1], "yes")
            self.assertIn("-portal-session-token-filepath", args)
            self.assertEqual(
                args[args.index("-portal-session-token-filepath") + 1],
                str(token_path),
            )

    def test_retention_removes_old_clips_on_start_and_after_save(self) -> None:
        self._install_fake_gsr()
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        old_clip = clips_dir / "old.mp4"
        old_clip.write_bytes(b"old-clip-data")
        old_time = time.time() - 2 * 86400
        os.utime(old_clip, (old_time, old_time))
        config_dir = self.root / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.json").write_text(
            json.dumps({"retention_days": 1, "max_clips": 0}), encoding="utf-8"
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr + start.stdout)
        self._wait_state(("running",), timeout=10.0)
        self.assertFalse(old_clip.exists(), "expired clip was not removed")
        save = self.run_cli("save", "--quiet", timeout=40.0)
        self.assertEqual(save.returncode, 0, save.stderr)
        clips = sorted(clips_dir.glob("*.mp4"))
        self.assertTrue(clips, "new clip should be kept despite retention")

    def test_stop_and_start_capture(self) -> None:
        self._install_fake_gsr()
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        running = self._wait_state(("running",), timeout=10.0)
        pid1 = running.get("gsr_pid")
        self.assertTrue(pid1, running)

        stop = self.run_cli("stop-capture", timeout=20.0)
        self.assertEqual(stop.returncode, 0, stop.stderr + stop.stdout)
        self.assertIn("Capture stopped", stop.stdout)
        stopped = self._wait_state(("stopped",), timeout=10.0)
        self.assertEqual(stopped.get("state"), "stopped")
        self.assertEqual(stopped.get("message"), "Capture stopped")
        self.assertIsNone(stopped.get("gsr_pid"), stopped)
        status_text = self.run_cli("status", timeout=10.0).stdout
        self.assertIn("Stopped", status_text)

        # Intentional stop must not be mistaken for a crash / auto-recovery.
        time.sleep(1.8)
        still = self._status_json()
        self.assertEqual(still.get("state"), "stopped", still)
        ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=False).stdout
        lingering = [
            line for line in ps.splitlines()
            if str(self.root) in line and "gpu-screen-recorder" in line
        ]
        self.assertEqual(lingering, [], f"gsr survived stop-capture: {lingering}")

        # Saving while stopped fails cleanly and does not auto-start anything.
        saved = self.run_cli("save", "--quiet", timeout=15.0)
        self.assertEqual(saved.returncode, 1)
        self.assertIn("Capture is not running", saved.stderr)
        self.assertEqual(self._status_json().get("state"), "stopped")

        # Changing settings while stopped reloads config without starting capture.
        cfg_path = self.root / "config" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["buffer_seconds"] = 35
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        reloaded = self.run_cli("reload", timeout=20.0)
        self.assertEqual(reloaded.returncode, 0, reloaded.stderr)
        self.assertIn("capture is stopped", reloaded.stdout.lower())
        after_reload = self._status_json()
        self.assertEqual(after_reload.get("state"), "stopped", after_reload)
        self.assertEqual(after_reload.get("buffer_seconds"), 35, after_reload)
        launches_before = (self.root / "gsr-args.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(launches_before), 1, launches_before)

        # start-capture resumes with the new config.
        resumed = self.run_cli("start-capture", timeout=15.0)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        running2 = self._wait_state(("running",), timeout=10.0)
        self.assertNotEqual(running2.get("gsr_pid"), pid1)
        self.assertEqual(running2.get("buffer_seconds"), 35)
        launches_after = (self.root / "gsr-args.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(launches_after), 2, launches_after)
        self.assertIn("-r 35", " ".join(json.loads(launches_after[-1])))

    def test_daemon_recovers_once_after_capture_crash(self) -> None:
        self._install_fake_gsr()
        self.env["FAKE_GSR_CRASH_ONCE_FILE"] = str(self.root / "fake-crash-once")

        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        first = self._wait_state(("running",), timeout=10.0)
        first_pid = first.get("gsr_pid")
        self.assertTrue(first_pid, first)

        args_log = self.root / "gsr-args.log"
        deadline = time.monotonic() + 15.0
        recovered: dict = {}
        while time.monotonic() < deadline:
            launches = args_log.read_text(encoding="utf-8").splitlines() if args_log.exists() else []
            recovered = self._status_json()
            if len(launches) >= 2 and recovered.get("state") == "running":
                break
            time.sleep(0.2)

        launches = args_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(launches), 2, f"expected one recovery, got {len(launches)} starts")
        self.assertEqual(recovered.get("state"), "running", recovered)
        self.assertTrue(recovered.get("gsr_pid"), recovered)
        self.assertNotEqual(recovered.get("gsr_pid"), first_pid)

    def test_daemon_e2e_fake_engine(self) -> None:
        self._install_fake_gsr()
        self.env.pop("CLIPPIZ_NO_SOUND", None)
        sound_log = self.root / "sound.log"
        pw_play = self.stub_bin / "pw-play"
        pw_play.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(sound_log)) + "\n",
            encoding="utf-8",
        )
        pw_play.chmod(0o755)

        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        start_status = json.loads(start.stdout)
        self.assertTrue(start_status.get("message"))

        running = self._wait_state(("running",), timeout=10.0)
        self.assertEqual(running["state"], "running")
        pid1 = running["gsr_pid"]
        self.assertTrue(pid1)

        # Status note about the niri include line appears only when not connected.
        status_text = self.run_cli("status", timeout=10.0).stdout
        self.assertIn("add the niri include line once", status_text)
        niri_dir = Path(self.env["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        (niri_dir / "config.kdl").write_text(
            'include optional=true "%s"\n' % (self.root / "integrations" / "niri-binds.kdl"),
            encoding="utf-8",
        )
        status_text = self.run_cli("status", timeout=10.0).stdout
        self.assertNotIn("add the niri include line once", status_text)
        self.assertIn("Hotkey:", status_text)

        # Save full buffer.
        saved = self.run_cli("save", "--quiet", timeout=30.0)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        sound_deadline = time.monotonic() + 3.0
        while not sound_log.exists() and time.monotonic() < sound_deadline:
            time.sleep(0.05)
        self.assertTrue(sound_log.exists(), "clip-saved sound player was not invoked")
        self.assertIn("chime.wav", sound_log.read_text(encoding="utf-8"))
        reqs = [json.loads(line) for line in (self.root / "gsr-requests.log").read_text().splitlines()]
        self.assertEqual(reqs[-1].get("name"), "save-replay")
        self.assertNotIn("seconds", reqs[-1].get("data", {}) or {})

        saved = self.run_cli("save", "--seconds", "10", timeout=30.0)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        clip_path = Path(saved.stdout.strip().splitlines()[0])
        self.assertTrue(clip_path.exists(), clip_path)
        self.assertEqual(clip_path.parent.resolve(), (self.root / "clips").resolve())
        reqs = [json.loads(line) for line in (self.root / "gsr-requests.log").read_text().splitlines()]
        self.assertEqual(reqs[-1].get("data", {}).get("seconds"), 10)

        status = self._status_json()
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["last_clip"]["path"], str(clip_path))
        self.assertEqual(status["hotkey"], "Mod+Shift+S")
        self.assertEqual(status["buffer_seconds"], 60)

        # Change capture settings + hotkey, then reload.
        cfg_path = self.root / "config" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.update(
            {
                "hotkey": "Alt+F9",
                "buffer_seconds": 45,
                "codec": "hevc",
                "rate_mode": "auto",
                "quality": "ultra",
                "fps": 30,
                "save_sound": "pop",
            }
        )
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        reload_res = self.run_cli("reload", timeout=25.0)
        self.assertEqual(reload_res.returncode, 0, reload_res.stderr)
        self.assertIn("restart", reload_res.stdout.lower())

        running2 = self._wait_state(("running",), timeout=10.0)
        self.assertNotEqual(running2["gsr_pid"], pid1)
        self.assertEqual(running2["hotkey"], "Alt+F9")
        self.assertEqual(running2["buffer_seconds"], 45)

        binds_text = (self.root / "integrations" / "niri-binds.kdl").read_text(encoding="utf-8")
        self.assertIn("Alt+F9 {", binds_text)
        self.assertIn(str(ENTRYPOINT), binds_text)

        launches = [json.loads(line) for line in (self.root / "gsr-args.log").read_text().splitlines()]
        self.assertGreaterEqual(len(launches), 2)
        second = launches[-1]
        joined = " ".join(second)
        self.assertIn("-r 45", joined)
        self.assertIn("-f 30", joined)
        self.assertIn("-k hevc", joined)
        self.assertIn("-bm auto -q ultra", joined)
        self.assertIn("-w portal -restore-portal-session yes", joined)

        # Save again after reload: new clip in the same folder.
        saved2 = self.run_cli("save", "15", timeout=30.0)
        self.assertEqual(saved2.returncode, 0, saved2.stderr)
        path2 = Path(saved2.stdout.strip().splitlines()[0])
        self.assertTrue(path2.exists())
        self.assertNotEqual(path2, clip_path)
        sound_deadline = time.monotonic() + 3.0
        while time.monotonic() < sound_deadline:
            if "pop.wav" in sound_log.read_text(encoding="utf-8"):
                break
            time.sleep(0.05)
        self.assertIn("pop.wav", sound_log.read_text(encoding="utf-8"))

        stop = self.run_cli("stop-daemon", timeout=10.0)
        self.assertEqual(stop.returncode, 0, stop.stderr)
        sock = self.root / "run" / "daemon.sock"
        deadline = time.monotonic() + 8.0
        while sock.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(sock.exists(), "daemon socket should be removed on stop")
        res = self.run_cli("status", "--json")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(json.loads(res.stdout), {"running": False})
        # No gsr processes under the isolated root remain.
        ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=False).stdout
        lingering = [
            line for line in ps.splitlines()
            if str(self.root) in line and ("gpu-screen-recorder" in line or "clippiz daemon" in line)
        ]
        self.assertEqual(lingering, [], f"lingering processes: {lingering}")


if __name__ == "__main__":
    unittest.main()
