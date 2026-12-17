"""build_playlist.build_timeline against a fake ytmusicapi client
(run: python3 -m unittest discover scripts)."""
import tempfile
import unittest
from pathlib import Path

import build_playlist
import ytm
from test_resolve import FakeClient, song

PROTOCOL = build_playlist.load_protocol(None)
SONGS = [
    song("40OAsTtdS3o", "Dermot Kennedy", "Lost", "Without Fear", 225),
    song("DUsUQCrXYYY", "Max Cooper", "Four Tones Reflected", "Feeling Is Structure", 429),
]


class BuildTimelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        ytm.STATE_DIR = Path(self.tmp.name)
        ytm.CATALOG_CACHE_FILE = ytm.STATE_DIR / "catalog-cache.json"

    def tearDown(self):
        ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR = self._orig
        self.tmp.cleanup()

    def timeline(self, tracks, used=None):
        plan = {"phases": [{"name": "Tracks", "tracks": tracks}]}
        return build_playlist.build_timeline(FakeClient(songs=SONGS), plan, PROTOCOL, check_lyrics=False,
                                             used=used or ytm.UsedTracks(), check_audio=False)

    def test_mismatch_is_blocking(self):
        _, issues = self.timeline(["Zoe Keating - Lost"])
        blocking = build_playlist.blocking_issues(issues)
        self.assertEqual(len(blocking), 1, issues)
        self.assertIn("MISMATCH: 'Zoe Keating - Lost' resolved to Dermot Kennedy - 'Lost'", blocking[0])

    def test_verified_track_has_no_issues(self):
        phases, issues = self.timeline(["Max Cooper - Four Tones Reflected"])
        self.assertEqual(issues, [])
        self.assertEqual(phases[0]["tracks"][0]["videoId"], "DUsUQCrXYYY")

    def test_used_track_is_still_caught(self):
        used = ytm.UsedTracks()
        used.add("DUsUQCrXYYY", "Max Cooper", "Four Tones Reflected", 429, source="an old session")
        phases, issues = self.timeline(["Max Cooper - Four Tones Reflected"], used)
        self.assertTrue(any("ALREADY USED" in i for i in build_playlist.blocking_issues(issues)), issues)
        self.assertEqual(phases[0]["tracks"], [])

    def test_duplicate_within_plan(self):
        _, issues = self.timeline(["Max Cooper - Four Tones Reflected",
                                   {"query": "Max Cooper - Four Tones Reflected", "videoId": "DUsUQCrXYYY"}])
        self.assertTrue(any("DUPLICATE in plan" in i for i in build_playlist.blocking_issues(issues)), issues)

    def test_invalid_entry_is_blocking(self):
        _, issues = self.timeline([{"qurey": "typo"}])
        self.assertTrue(any("INVALID ENTRY" in i for i in build_playlist.blocking_issues(issues)), issues)

    def test_bare_video_id(self):
        phases, issues = self.timeline(["DUsUQCrXYYY"])
        self.assertEqual(phases[0]["tracks"][0]["title"], "Four Tones Reflected")
        self.assertEqual(build_playlist.blocking_issues(issues), [])

    def test_one_word_query_read_as_video_id_says_how_to_fix(self):
        _, issues = self.timeline(["Thunderbird"])
        self.assertEqual(len(build_playlist.blocking_issues(issues)), 1)
        self.assertIn('NOT FOUND (pinned videoId Thunderbird)', issues[0])
        self.assertIn('write it as {"query": "Thunderbird"}', issues[0])


if __name__ == "__main__":
    unittest.main()
