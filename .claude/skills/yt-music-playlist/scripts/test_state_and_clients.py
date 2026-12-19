"""State/data directory overrides, the unauthenticated reader, and that
dry-runs never build a writer (run: python3 -m unittest discover scripts)."""
import contextlib
import importlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_playlist
import ytm
from test_resolve import FakeClient, song

HOME_STATE = Path.home() / ".local" / "share" / "yt-music-playlist"
# Keep a real data repo (a sibling of this checkout, or in ~) out of these tests.
NO_DATA_REPO = {"YTM_DATA_REPO_NAME": "no-such-data-repo-for-tests"}
SONGS = [song("hOpEhOpE123", "Max Cooper", "Hope", "Emergence", 301)]


def reload_with_env(env):
    """Reload ytm and audio under env; returns (ytm, audio). Restore with
    reload_with_env(None), which reloads them under the real environment."""
    import audio

    with mock.patch.dict(os.environ, env or {}, clear=env is not None):
        importlib.reload(ytm)
        importlib.reload(audio)
    return ytm, audio


class DirsTest(unittest.TestCase):
    def tearDown(self):
        reload_with_env(None)

    def test_defaults_are_unchanged(self):
        y, a = reload_with_env({**NO_DATA_REPO, "HOME": str(Path.home())})
        self.assertEqual(y.STATE_DIR, HOME_STATE)
        self.assertEqual(y.DATA_DIR, HOME_STATE)
        self.assertEqual(y.AUTH_FILE, HOME_STATE / "browser.json")
        self.assertEqual(y.LYRICS_CACHE_FILE, HOME_STATE / "lyrics-cache.json")
        self.assertEqual(y.CATALOG_CACHE_FILE, HOME_STATE / "catalog-cache.json")
        self.assertEqual(a.FEATURES_CACHE_FILE, HOME_STATE / "audio-features.json")
        self.assertEqual(a.MODELS_DIR, HOME_STATE / "models")

    def test_env_overrides(self):
        y, a = reload_with_env({**NO_DATA_REPO, "HOME": str(Path.home()), "YTM_STATE_DIR": "/s", "YTM_DATA_DIR": "/d"})
        self.assertEqual((y.STATE_DIR, y.DATA_DIR), (Path("/s"), Path("/d")))
        self.assertEqual(y.AUTH_FILE, Path("/s/browser.json"))
        self.assertEqual(y.CATALOG_CACHE_FILE, Path("/s/catalog-cache.json"))
        self.assertEqual(y.LYRICS_CACHE_FILE, Path("/d/lyrics-cache.json"))
        self.assertEqual(a.FEATURES_CACHE_FILE, Path("/d/audio-features.json"))
        self.assertEqual(a.EMBEDDINGS_CACHE_FILE, Path("/d/audio-embeddings.json"))
        self.assertEqual(a.VOICE_VERDICTS_FILE, Path("/d/voice-verdicts.json"))
        self.assertEqual((a.MODELS_DIR, a.AUDIO_TMP_DIR), (Path("/s/models"), Path("/s/audio-tmp")))

    def test_data_dir_follows_state_dir(self):
        y, _ = reload_with_env({**NO_DATA_REPO, "HOME": str(Path.home()), "YTM_STATE_DIR": "/s"})
        self.assertEqual(y.DATA_DIR, Path("/s"))


class ReaderTest(unittest.TestCase):
    def test_reader_makes_no_network_call(self):
        import requests

        with mock.patch.object(requests.Session, "request", side_effect=AssertionError("network")), \
             mock.patch.dict(os.environ, {"YTM_READ_AUTH": ""}):
            reader = ytm.get_reader()
        self.assertEqual(reader.auth_type.name, "UNAUTHORIZED")

    def test_unreadable_playlist_raises_a_clear_error(self):
        from ytmusicapi import YTMusic

        with mock.patch.dict(os.environ, {"YTM_READ_AUTH": ""}), \
             mock.patch.object(YTMusic, "get_playlist", side_effect=KeyError("contents")):
            with self.assertRaisesRegex(ytm.PlaylistUnreadable, "private or doesn't exist"):
                ytm.get_reader().get_playlist("PLxxxxxxxx")

    def test_writer_without_credentials_says_how_to_fix(self):
        import youtube_api

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ytm, "STATE_DIR", Path(tmp)), \
             mock.patch.object(ytm, "AUTH_FILE", Path(tmp) / "browser.json"):
            with mock.patch.dict(os.environ, {"YTM_WRITER": "", "YTM_GOOGLE_OAUTH_JSON": ""}):
                with self.assertRaisesRegex(youtube_api.CredentialsError, "setup_auth.py --google"):
                    ytm.get_writer()
            with mock.patch.dict(os.environ, {"YTM_WRITER": "browser"}):
                with self.assertRaisesRegex(FileNotFoundError, "setup_auth.py"):
                    ytm.get_writer()
            with mock.patch.dict(os.environ, {"YTM_WRITER": "cookies"}):
                with self.assertRaisesRegex(ValueError, "dataapi"):
                    ytm.get_writer()

    def test_writer_backend_selection(self):
        import youtube_api

        with mock.patch.object(youtube_api.DataApiWriter, "from_credentials", return_value="api"), \
             mock.patch.object(ytm, "BrowserWriter", return_value="browser"), \
             mock.patch.object(ytm, "AUTH_FILE", mock.Mock(exists=lambda: True)):
            with mock.patch.dict(os.environ, {"YTM_WRITER": ""}):
                self.assertEqual(ytm.get_writer(), "api")
            with mock.patch.dict(os.environ, {"YTM_WRITER": "browser"}):
                self.assertEqual(ytm.get_writer(), "browser")


class PlaylistReader(FakeClient):
    def get_playlist(self, playlist_id, limit=None):
        return {"title": "Live", "tracks": [{**SONGS[0], "setVideoId": None}]}


def no_writer():
    raise AssertionError("a dry-run must not build a writer")


class DryRunNeedsNoWriterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        ytm.STATE_DIR = Path(self.tmp.name)
        ytm.CATALOG_CACHE_FILE = ytm.STATE_DIR / "catalog-cache.json"
        self.plan = Path(self.tmp.name) / "plan.json"
        self.plan.write_text(json.dumps({"phases": [{"name": "Tracks", "tracks": ["Max Cooper - Hope"]}]}))
        patcher = mock.patch.object(build_playlist, "get_writer", side_effect=no_writer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR = self._orig
        self.tmp.cleanup()

    def run_quietly(self, fn, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn(*args, **kwargs)

    def test_plan_dry_run(self):
        rc = self.run_quietly(build_playlist.cmd_plan, PlaylistReader(songs=SONGS), str(self.plan),
                              build_playlist.load_protocol(None), None, dry_run=True,
                              check_lyrics=False, check_audio=False)
        self.assertEqual(rc, 0)

    def test_sync_dry_run(self):
        rc = self.run_quietly(build_playlist.cmd_sync, PlaylistReader(songs=SONGS), "PLx", str(self.plan),
                              build_playlist.load_protocol(None), None, dry_run=True,
                              check_lyrics=False, check_audio=False)
        self.assertEqual(rc, 0)

    def test_live_create_builds_the_writer(self):
        with self.assertRaisesRegex(AssertionError, "must not build a writer"):
            self.run_quietly(build_playlist.cmd_plan, PlaylistReader(songs=SONGS), str(self.plan),
                             build_playlist.load_protocol(None), None, dry_run=False,
                             check_lyrics=False, check_audio=False)


if __name__ == "__main__":
    unittest.main()
