"""Data-repo discovery, exclude-dir precedence, the cloud refusal and
playlist-id parsing. Never touches a real data repo or ~/.local/share
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_playlist
import ytm

PROTOCOL_PATH = Path(__file__).resolve().parents[2] / "ketamine-infusion-playlist" / "protocol.json"


def make_root(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / ytm.DATA_ROOT_MARKER).write_text("")
    return path


class FindDataRootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        # A fake skills checkout: <base>/skills/.claude/skills/yt-music-playlist/scripts/ytm.py
        self.script = self.base / "skills" / ".claude" / "skills" / "yt-music-playlist" / "scripts" / "ytm.py"
        self.script.parent.mkdir(parents=True)
        self.script.write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    def find(self, env=None):
        return ytm.find_data_root(env or {}, start=self.script, home=self.home)

    def test_env_wins(self):
        explicit = make_root(self.base / "elsewhere")
        make_root(self.base / "personal-playlist-data")
        (self.base / "skills" / ".git").mkdir()
        self.assertEqual(self.find({"YTM_DATA_ROOT": str(explicit)}), explicit)

    def test_env_without_marker_raises(self):
        (self.base / "empty").mkdir()
        with self.assertRaisesRegex(ytm.DataRootError, "marker"):
            self.find({"YTM_DATA_ROOT": str(self.base / "empty")})

    def test_sibling_of_a_checkout(self):
        (self.base / "skills" / ".git").mkdir()
        root = make_root(self.base / "personal-playlist-data")
        self.assertEqual(self.find(), root)

    def test_sibling_of_a_worktree(self):
        (self.base / "skills" / ".git").write_text("gitdir: /somewhere/.git/worktrees/skills\n")
        root = make_root(self.base / "personal-playlist-data")
        self.assertEqual(self.find(), root)

    def test_repo_name_override(self):
        (self.base / "skills" / ".git").mkdir()
        make_root(self.base / "personal-playlist-data")
        other = make_root(self.base / "my-data")
        self.assertEqual(self.find({"YTM_DATA_REPO_NAME": "my-data"}), other)

    def test_home_fallback(self):
        root = make_root(self.home / "personal-playlist-data")
        self.assertEqual(self.find(), root)

    def test_dir_without_marker_is_ignored(self):
        (self.base / "skills" / ".git").mkdir()
        (self.base / "personal-playlist-data").mkdir()
        self.assertIsNone(self.find())

    def test_none_means_legacy_paths(self):
        self.assertIsNone(self.find())
        state = Path("/state")
        self.assertEqual(ytm.default_data_dir({}, state_dir=state, data_root=None), state)
        self.assertEqual(ytm.default_data_dir({}, state_dir=state, data_root=Path("/root")),
                         Path("/root/yt-music-playlist"))
        self.assertEqual(ytm.default_data_dir({"YTM_DATA_DIR": "/d"}, state_dir=state, data_root=Path("/root")),
                         Path("/d"))


class WithDataRoot(unittest.TestCase):
    """Runs with ytm.DATA_ROOT patched to a tmp data root (or None)."""

    root_present = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name) / "data") if self.root_present else None
        patcher = mock.patch.object(ytm, "DATA_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()


class ExcludeDirWithDataRootTest(WithDataRoot):
    def test_data_repo_wins_over_legacy(self):
        protocol = build_playlist.load_protocol(str(PROTOCOL_PATH))
        self.assertEqual(build_playlist.resolve_exclude_dir(None, protocol, str(PROTOCOL_PATH)),
                         (str(self.root / "ketamine-infusion-playlist"), "data repo"))

    def test_cli_wins(self):
        protocol = build_playlist.load_protocol(str(PROTOCOL_PATH))
        self.assertEqual(build_playlist.resolve_exclude_dir("/x", protocol, str(PROTOCOL_PATH)), ("/x", "--exclude-dir"))

    def test_plans_dir(self):
        self.assertEqual(ytm.plans_dir("ketamine-infusion-playlist"), self.root / "ketamine-infusion-playlist" / "plans")


class ExcludeDirLegacyTest(WithDataRoot):
    root_present = False

    def test_legacy_path(self):
        protocol = build_playlist.load_protocol(str(PROTOCOL_PATH))
        path, source = build_playlist.resolve_exclude_dir(None, protocol, str(PROTOCOL_PATH))
        self.assertEqual((path, source), (os.path.expanduser("~/.local/share/ketamine-playlist"), "legacy"))

    def test_no_protocol_no_tracking(self):
        self.assertEqual(build_playlist.resolve_exclude_dir(None, build_playlist.load_protocol(None), None),
                         (None, None))

    def test_plans_dir_is_tmp(self):
        self.assertEqual(ytm.plans_dir("ketamine-infusion-playlist"), Path("/tmp"))


class CloudRefusalTest(WithDataRoot):
    root_present = False

    def run_main(self, *argv):
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["build_playlist.py", *argv]), \
             mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}), \
             mock.patch.object(build_playlist, "get_reader", side_effect=AssertionError("reader built")), \
             mock.patch.object(build_playlist, "get_writer", side_effect=AssertionError("writer built")), \
             contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            try:
                rc = build_playlist.main()
            except AssertionError as exc:
                rc = str(exc)
        return rc, err.getvalue()

    def plan(self):
        path = Path(self.tmp.name) / "plan.json"
        path.write_text(json.dumps({"phases": [{"name": "Build", "tracks": []}]}))
        return str(path)

    def test_live_create_refused_before_any_client(self):
        rc, err = self.run_main("--protocol", str(PROTOCOL_PATH), "--plan", self.plan())
        self.assertEqual(rc, 2)
        self.assertIn("Refusing", err)

    def test_finalize_refused(self):
        rc, _ = self.run_main("--protocol", str(PROTOCOL_PATH), "--finalize", "PL9yl9AZo1F721DgtKrS0ipAJ5uqHqsS6A")
        self.assertEqual(rc, 2)

    def test_dry_run_warns_and_goes_on(self):
        rc, err = self.run_main("--protocol", str(PROTOCOL_PATH), "--plan", self.plan(), "--dry-run")
        self.assertEqual(rc, "reader built")  # got past the refusal
        self.assertIn("can't catch reused tracks", err)

    def test_explicit_exclude_dir_is_allowed(self):
        rc, _ = self.run_main("--protocol", str(PROTOCOL_PATH), "--plan", self.plan(),
                              "--exclude-dir", self.tmp.name)
        self.assertEqual(rc, "reader built")

    def test_local_is_unaffected(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": ""}):
            err = io.StringIO()
            with mock.patch.object(sys, "argv", ["b", "--protocol", str(PROTOCOL_PATH), "--plan", self.plan()]), \
                 mock.patch.object(build_playlist, "get_reader", side_effect=AssertionError("reader built")), \
                 contextlib.redirect_stderr(err):
                with self.assertRaisesRegex(AssertionError, "reader built"):
                    build_playlist.main()


class ParsePlaylistIdTest(unittest.TestCase):
    def test_forms(self):
        pid = "PL9yl9AZo1F721DgtKrS0ipAJ5uqHqsS6A"
        for arg in (pid, f"https://music.youtube.com/playlist?list={pid}",
                    f"https://music.youtube.com/playlist?list={pid}&si=AbCdEf123",
                    f"https://www.youtube.com/watch?v=hOpEhOpE123&list={pid}&index=2",
                    f"youtube.com/playlist?list={pid}", f" {pid} "):
            self.assertEqual(build_playlist.parse_playlist_id(arg), pid, arg)

    def test_garbage(self):
        for arg in ("https://example.com/playlist?list=PL9yl9AZo1F721Dg", "not an id", "PL123",
                    "https://music.youtube.com/watch?v=hOpEhOpE123"):
            with self.assertRaises(ValueError, msg=arg):
                build_playlist.parse_playlist_id(arg)


if __name__ == "__main__":
    unittest.main()
