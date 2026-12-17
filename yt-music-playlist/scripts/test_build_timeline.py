"""build_playlist.build_timeline and plan pinning against a fake ytmusicapi
client (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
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
    song("hOpEhOpE123", "Max Cooper", "Hope", "Emergence", 301),
]


def timeline(tracks, used=None):
    plan = {"phases": [{"name": "Tracks", "tracks": tracks}]}
    return build_playlist.build_timeline(FakeClient(songs=SONGS), plan, PROTOCOL, check_lyrics=False,
                                         used=used or ytm.UsedTracks(), check_audio=False)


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
        return timeline(tracks, used)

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


class DryRunPinningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        ytm.STATE_DIR = Path(self.tmp.name)
        ytm.CATALOG_CACHE_FILE = ytm.STATE_DIR / "catalog-cache.json"
        self.plan_path = Path(self.tmp.name) / "plan.json"

    def tearDown(self):
        ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR = self._orig
        self.tmp.cleanup()

    def dry_run(self, tracks=None, pin=True):
        if tracks is not None:
            self.plan_path.write_text(json.dumps({"title": "T", "phases": [{"name": "Tracks", "tracks": tracks}]}))
        client = FakeClient(songs=SONGS)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build_playlist.cmd_plan(client, str(self.plan_path), PROTOCOL, None, dry_run=True,
                                    check_lyrics=False, check_audio=False, pin=pin)
        return client, out.getvalue()

    def tracks(self):
        return json.loads(self.plan_path.read_text())["phases"][0]["tracks"]

    def test_pins_only_verified_tracks(self):
        _, out = self.dry_run(["Max Cooper - Hope", "Max Cooper - Four Tones Reflectd", "Zoe Keating - Lost"])
        self.assertEqual(self.tracks(), [
            {"query": "Max Cooper - Hope", "videoId": "hOpEhOpE123"},
            "Max Cooper - Four Tones Reflectd",  # close: left for a person to check
            "Zoe Keating - Lost",                # mismatch
        ])
        self.assertIn("Pinned 1 verified track(s)", out)
        self.assertIn("1 approximate match(es) left unpinned", out)

    def test_no_pin_leaves_plan_byte_identical(self):
        self.plan_path.write_text('{"phases": [{"name": "Tracks", "tracks": ["Max Cooper - Hope"]}]}')
        before = self.plan_path.read_bytes()
        self.dry_run(pin=False)
        self.assertEqual(self.plan_path.read_bytes(), before)

    def test_second_run_on_pinned_plan_does_not_search(self):
        first, _ = self.dry_run(["Max Cooper - Hope", "Max Cooper - Four Tones Reflected"])
        self.assertIn("songs", first.calls)
        second, _ = self.dry_run()
        self.assertEqual(second.calls, ["watch", "watch"])

    def test_bare_video_ids_stay_strings(self):
        self.plan_path.write_text('{"phases": [{"name": "Tracks", "tracks": ["DUsUQCrXYYY"]}]}')
        before = self.plan_path.read_bytes()
        self.dry_run()
        self.assertEqual(self.plan_path.read_bytes(), before)

    def test_pinned_track_whose_query_changed_is_flagged_not_blocked(self):
        _, issues = timeline([{"query": "Max Cooper - Let There Be", "videoId": "DUsUQCrXYYY"}])
        flagged = [i for i in issues if "PINNED TRACK DOESN'T MATCH ITS QUERY" in i]
        self.assertEqual(len(flagged), 1, issues)
        self.assertIn("'Four Tones Reflected' != 'Let There Be'", flagged[0])
        self.assertEqual(build_playlist.blocking_issues(issues), [])

    def test_dump_plan_keeps_one_entry_per_line(self):
        self.dry_run(["Max Cooper - Hope", {"query": "Max Cooper - Four Tones Reflected", "album": "Feeling Is Structure"}])
        lines = self.plan_path.read_text().splitlines()
        self.assertIn('        {"query": "Max Cooper - Hope", "videoId": "hOpEhOpE123"},', lines)
        self.assertIn('        {"query": "Max Cooper - Four Tones Reflected", "album": "Feeling Is Structure", '
                      '"videoId": "DUsUQCrXYYY"}', lines)


if __name__ == "__main__":
    unittest.main()
