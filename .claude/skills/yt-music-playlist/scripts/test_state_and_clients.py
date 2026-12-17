"""State/data directory overrides (run: python3 -m unittest discover scripts)."""
import importlib
import os
import unittest
from pathlib import Path
from unittest import mock

import ytm

HOME_STATE = Path.home() / ".local" / "share" / "yt-music-playlist"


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
        y, a = reload_with_env({"HOME": str(Path.home())})
        self.assertEqual(y.STATE_DIR, HOME_STATE)
        self.assertEqual(y.DATA_DIR, HOME_STATE)
        self.assertEqual(y.AUTH_FILE, HOME_STATE / "browser.json")
        self.assertEqual(y.LYRICS_CACHE_FILE, HOME_STATE / "lyrics-cache.json")
        self.assertEqual(y.CATALOG_CACHE_FILE, HOME_STATE / "catalog-cache.json")
        self.assertEqual(a.FEATURES_CACHE_FILE, HOME_STATE / "audio-features.json")
        self.assertEqual(a.MODELS_DIR, HOME_STATE / "models")

    def test_env_overrides(self):
        y, a = reload_with_env({"HOME": str(Path.home()), "YTM_STATE_DIR": "/s", "YTM_DATA_DIR": "/d"})
        self.assertEqual((y.STATE_DIR, y.DATA_DIR), (Path("/s"), Path("/d")))
        self.assertEqual(y.AUTH_FILE, Path("/s/browser.json"))
        self.assertEqual(y.CATALOG_CACHE_FILE, Path("/s/catalog-cache.json"))
        self.assertEqual(y.LYRICS_CACHE_FILE, Path("/d/lyrics-cache.json"))
        self.assertEqual(a.FEATURES_CACHE_FILE, Path("/d/audio-features.json"))
        self.assertEqual(a.EMBEDDINGS_CACHE_FILE, Path("/d/audio-embeddings.json"))
        self.assertEqual(a.VOICE_VERDICTS_FILE, Path("/d/voice-verdicts.json"))
        self.assertEqual((a.MODELS_DIR, a.AUDIO_TMP_DIR), (Path("/s/models"), Path("/s/audio-tmp")))

    def test_data_dir_follows_state_dir(self):
        y, _ = reload_with_env({"HOME": str(Path.home()), "YTM_STATE_DIR": "/s"})
        self.assertEqual(y.DATA_DIR, Path("/s"))


if __name__ == "__main__":
    unittest.main()
