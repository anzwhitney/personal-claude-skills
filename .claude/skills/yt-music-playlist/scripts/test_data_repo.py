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

import analyze_tracks
import build_playlist
import ytm

PROTOCOL = {"data_subdir": "my-skill", "exclude_dir": "~/.local/share/my-skill"}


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
        self.protocol_path = str(Path(self.tmp.name) / "my-skill-protocol.json")
        Path(self.protocol_path).write_text(json.dumps(PROTOCOL))
        patcher = mock.patch.object(ytm, "DATA_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()


class ExcludeDirWithDataRootTest(WithDataRoot):
    def test_data_repo_wins_over_legacy(self):
        protocol = build_playlist.load_protocol(self.protocol_path)
        self.assertEqual(build_playlist.resolve_exclude_dir(None, protocol, self.protocol_path),
                         (str(self.root / "my-skill"), "data repo"))

    def test_cli_wins(self):
        protocol = build_playlist.load_protocol(self.protocol_path)
        self.assertEqual(build_playlist.resolve_exclude_dir("/x", protocol, self.protocol_path), ("/x", "--exclude-dir"))

    def test_plans_dir(self):
        self.assertEqual(ytm.plans_dir("my-skill"), self.root / "my-skill" / "plans")


class CandidatePoolsTest(WithDataRoot):
    """Pools live in the data repo beside the exclude lists, so a new one works
    everywhere without a change to the skills repo."""

    A, B = "PLaaaaaaaaaaaa", "PLbbbbbbbbbbbb"

    def setUp(self):
        super().setUp()
        self.folder = self.root / "my-skill"
        self.protocol = Path(self.tmp.name) / "protocol.json"
        self.protocol.write_text(json.dumps({"data_subdir": "my-skill"}))

    def run_main(self, *argv):
        reader = mock.Mock()
        reader.get_playlist.side_effect = lambda pid, limit=None: {"title": f"title of {pid}", "tracks": [
            {"videoId": f"{pid[-10:]}1", "title": "T", "artists": [{"name": "X"}], "isAvailable": False}]}
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["b", "--protocol", str(self.protocol), *argv]), \
             mock.patch.object(build_playlist, "get_reader", return_value=reader), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return build_playlist.main(), out.getvalue()

    def saved(self):
        return ytm.load_candidate_pools(self.folder)

    def test_add_list_update_remove(self):
        rc, _ = self.run_main("--add-pool", f"https://music.youtube.com/playlist?list={self.A}", "--note", "calm")
        self.assertEqual((rc, self.saved()), (0, [{"id": self.A, "name": f"title of {self.A}", "note": "calm"}]))
        self.run_main("--add-pool", self.A, self.B)  # no --note: the old one stays
        self.assertEqual([(p["id"], p.get("note")) for p in self.saved()], [(self.A, "calm"), (self.B, None)])
        self.assertIn("calm", self.run_main("--list-pools")[1])
        self.assertEqual(self.run_main("--remove-pool", self.A)[0], 0)
        self.assertEqual([p["id"] for p in self.saved()], [self.B])
        self.assertEqual(self.run_main("--remove-pool", self.A)[0], 2)

    def test_added_pools_are_used_by_default(self):
        self.run_main("--add-pool", self.A)
        self.assertIn(f"({self.A}) [candidate pool", self.run_main("--check-availability")[1])
        self.assertIn(f"would remove from 'title of {self.A}'", self.run_main("--prune-unavailable", "--dry-run")[1])
        reader = mock.Mock()
        reader.get_playlist.return_value = {"tracks": [{"videoId": "x", "title": "T", "artists": [{"name": "X"}]}]}
        items = analyze_tracks.pool_items(reader, str(self.protocol))
        self.assertEqual([i["label"] for i in items], ["X - T"])

    def test_a_playlist_is_a_pool_or_excluded_never_both(self):
        self.run_main("--add-pool", self.A)
        self.assertEqual(self.run_main("--add-exclude", self.A, self.B)[0], 2)
        self.assertEqual(self.run_main("--finalize", self.A)[0], 2)
        self.assertEqual(ytm.load_exclude_list(self.folder), [])
        self.run_main("--add-exclude", self.B)
        self.assertEqual(self.run_main("--add-pool", self.B)[0], 2)
        self.assertEqual([p["id"] for p in self.saved()], [self.A])

    def test_protocol_pools_still_count(self):
        protocol = {"candidate_playlists": [{"id": self.A, "name": "old"}, {"id": self.B, "name": "b"}]}
        ytm.save_candidate_pools(self.folder, [{"id": self.A, "name": "new"}])
        self.assertEqual([p["name"] for p in build_playlist.candidate_pools(protocol, str(self.folder))], ["new", "b"])
        self.assertEqual(len(build_playlist.candidate_pools(protocol, None)), 2)


class ExcludeDirLegacyTest(WithDataRoot):
    root_present = False

    def test_legacy_path(self):
        protocol = build_playlist.load_protocol(self.protocol_path)
        path, source = build_playlist.resolve_exclude_dir(None, protocol, self.protocol_path)
        self.assertEqual((path, source), (os.path.expanduser("~/.local/share/my-skill"), "legacy"))

    def test_no_protocol_no_tracking(self):
        self.assertEqual(build_playlist.resolve_exclude_dir(None, build_playlist.load_protocol(None), None),
                         (None, None))

    def test_plans_dir_is_tmp(self):
        self.assertEqual(ytm.plans_dir("my-skill"), Path("/tmp"))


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
        rc, err = self.run_main("--protocol", self.protocol_path, "--plan", self.plan())
        self.assertEqual(rc, 2)
        self.assertIn("Refusing", err)

    def test_finalize_refused(self):
        rc, _ = self.run_main("--protocol", self.protocol_path, "--finalize", "PL9yl9AZo1F721DgtKrS0ipAJ5uqHqsS6A")
        self.assertEqual(rc, 2)

    def test_add_pool_refused(self):
        rc, _ = self.run_main("--protocol", self.protocol_path, "--add-pool", "PL9yl9AZo1F721DgtKrS0ipAJ5uqHqsS6A")
        self.assertEqual(rc, 2)

    def test_dry_run_warns_and_goes_on(self):
        rc, err = self.run_main("--protocol", self.protocol_path, "--plan", self.plan(), "--dry-run")
        self.assertEqual(rc, "reader built")  # got past the refusal
        self.assertIn("can't catch reused tracks", err)

    def test_explicit_exclude_dir_is_allowed(self):
        rc, _ = self.run_main("--protocol", self.protocol_path, "--plan", self.plan(),
                              "--exclude-dir", self.tmp.name)
        self.assertEqual(rc, "reader built")

    def test_local_is_unaffected(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": ""}):
            err = io.StringIO()
            with mock.patch.object(sys, "argv", ["b", "--protocol", self.protocol_path, "--plan", self.plan()]), \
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
