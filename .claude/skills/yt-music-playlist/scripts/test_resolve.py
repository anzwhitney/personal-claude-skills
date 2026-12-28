"""Resolver escalation and pinning, against a fake ytmusicapi client
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import ytm


def song(vid, artist, title, album, secs):
    return {"videoId": vid, "title": title, "artists": [{"name": artist}], "album": {"name": album},
            "duration_seconds": secs}


class FakeClient:
    def __init__(self, songs=(), videos=(), albums=None, artist="Max Cooper", uploads=None):
        self.songs, self.videos, self.albums, self.artist = list(songs), list(videos), albums or {}, artist
        self.uploads = uploads  # get_song() videoDetails, for ids without a watch playlist
        self.calls = []

    def search(self, query, filter=None, limit=20):
        self.calls.append(filter)
        if filter == "artists":
            return [{"artist": self.artist, "browseId": "UCartist"}] if self.albums and query == self.artist else []
        return self.songs if filter == "songs" else self.videos

    def get_artist(self, browse_id):
        return {"albums": {"results": [{"browseId": b} for b in self.albums]}}

    def get_album(self, browse_id):
        title, tracks = self.albums[browse_id]
        return {"title": title, "tracks": tracks}

    def get_watch_playlist(self, videoId, limit=1):
        self.calls.append("watch")
        for t in self.songs + self.videos:
            if t["videoId"] == videoId:
                return {"tracks": [{**t, "length": "7:09", "videoType": "MUSIC_VIDEO_TYPE_ATV"}]}
        return {"tracks": []}

    def get_song(self, videoId):
        self.calls.append("song")
        song = (self.uploads or {}).get(videoId)
        return {"videoDetails": song} if song else {"playabilityStatus": {"status": "ERROR"}}


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        ytm.STATE_DIR = Path(self.tmp.name)
        ytm.CATALOG_CACHE_FILE = ytm.STATE_DIR / "catalog-cache.json"

    def tearDown(self):
        ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR = self._orig
        self.tmp.cleanup()

    def test_picks_verified_match_not_top_hit(self):
        client = FakeClient(songs=[
            song("sv3X1tVJB6A", "Max Cooper", "Four Tone Reflections", "Chromos", 756),
            song("DUsUQCrXYYY", "Max Cooper", "Four Tones Reflected", "Feeling Is Structure", 429),
        ])
        t = ytm.resolve_entry(client, "Max Cooper - Four Tones Reflected")
        self.assertEqual((t["videoId"], t["match"]["status"]), ("DUsUQCrXYYY", "ok"))
        self.assertEqual(client.calls, ["songs"])  # no escalation once verified

    def test_escalates_to_catalog(self):
        client = FakeClient(
            songs=[song("W-1-lcpWnyA", "Max Cooper", "Peace Exists Here", "On Being", 278)],
            albums={"MPREb1": ("Yearning for the Infinite", [
                {"videoId": "ZjCgJjFd1R4", "title": "Let There Be", "artists": [{"name": "Max Cooper"}],
                 "duration_seconds": 238}])},
        )
        t = ytm.resolve_entry(client, "Max Cooper - Let There Be")
        self.assertEqual((t["videoId"], t["matched_filter"], t["album"]), ("ZjCgJjFd1R4", "catalog", "Yearning for the Infinite"))
        self.assertTrue(ytm.CATALOG_CACHE_FILE.exists())

    def test_dashless_query_escalates_to_named_artists_catalog(self):
        # Live 2026-12-17: "Tibetan Eclipse Thunder Bliss" finds only other
        # Tibetan Eclipse tracks among songs; Thunder Bliss is in the catalog.
        client = FakeClient(
            songs=[song("MtGd1AYagWE", "Tibetan Eclipse", "Deep Thunder",
                        "Wind Chimes Sing to the Sky: Mystical Storms in Tibet", 190),
                   song("5MJqvdQ0Lyg", "Tibetan Eclipse", "Twilight Thunderstorm Sounds",
                        "Echoes of Wind Chimes in a Himalayan Thunderstorm", 301)],
            albums={"MPREb_he": ("Himalayan Thunderstorms and the Silent Wisdom of Wind Chimes", [
                {"videoId": "885Aucjd-FE", "title": "Thunder Bliss", "artists": [{"name": "Tibetan Eclipse"}],
                 "duration_seconds": 272}])},
            artist="Tibetan Eclipse",
        )
        t = ytm.resolve_entry(client, "Tibetan Eclipse Thunder Bliss")
        self.assertEqual((t["videoId"], t["matched_filter"], t["match"]["status"]), ("885Aucjd-FE", "catalog", "ok"))

    def test_unmatched_is_mismatch_not_none(self):
        client = FakeClient(songs=[song("40OAsTtdS3o", "Dermot Kennedy", "Lost", "Without Fear", 225)])
        t = ytm.resolve_entry(client, "Zoe Keating - Lost")
        self.assertEqual(t["match"]["status"], "mismatch")
        self.assertEqual(client.calls, ["songs", "artists", "videos"])

    def test_pinned(self):
        client = FakeClient(songs=[song("DUsUQCrXYYY", "Max Cooper", "Four Tones Reflected", "Feeling Is Structure", 429)])
        t = ytm.resolve_entry(client, {"query": "Max Cooper - Hope", "videoId": "DUsUQCrXYYY"})
        self.assertEqual(t["match"]["status"], "pinned")
        self.assertTrue(t["match"]["notes"][0].startswith("pinned despite"))
        self.assertEqual(t["duration_seconds"], 429)
        self.assertEqual(client.calls, ["watch"])

    def test_bare_video_id_entry_is_looked_up_not_searched(self):
        client = FakeClient(songs=[song("DUsUQCrXYYY", "Max Cooper", "Four Tones Reflected", "Feeling Is Structure", 429)])
        self.assertEqual(ytm.normalize_entry("DUsUQCrXYYY"),
                         {"query": None, "videoId": "DUsUQCrXYYY", "album": None, "duration": None})
        t = ytm.resolve_entry(client, "DUsUQCrXYYY")
        self.assertEqual((t["videoId"], t["title"], t["match"]["status"]),
                         ("DUsUQCrXYYY", "Four Tones Reflected", "pinned"))
        self.assertEqual(client.calls, ["watch"])

    def test_video_id_falls_back_to_get_song(self):
        client = FakeClient(uploads={"ZGnWdL09Buk": {
            "videoId": "ZGnWdL09Buk", "title": "Forest Walk", "author": "Nature Sounds - Topic",
            "lengthSeconds": "512"}})
        t = ytm.resolve_entry(client, "ZGnWdL09Buk")
        self.assertEqual((t["artist"], t["title"], t["duration_seconds"]), ("Nature Sounds", "Forest Walk", 512))
        self.assertEqual(client.calls, ["watch", "song"])
        self.assertIsNone(ytm.resolve_entry(client, "Thunderbird"))  # 11 chars: read as an id

    def test_lookup_videos_matches_single_lookups(self):
        client = FakeClient(songs=[song("DUsUQCrXYYY", "Max Cooper", "Hope", "Emergence", 429)])
        got = ytm.lookup_videos(client, ["DUsUQCrXYYY", "ZGnWdL09Buk", "DUsUQCrXYYY"])
        self.assertEqual(client.calls.count("watch"), 2)  # one per distinct id
        self.assertEqual(got, {"DUsUQCrXYYY": ytm.lookup_video(client, "DUsUQCrXYYY"), "ZGnWdL09Buk": None})

    def test_resolve_with_lookups_makes_no_calls(self):
        client = FakeClient(songs=[song("DUsUQCrXYYY", "Max Cooper", "Hope", "Emergence", 429)])
        lookups = ytm.lookup_videos(client, ["DUsUQCrXYYY", "ZGnWdL09Buk"])
        client.calls.clear()
        a = ytm.resolve_entry(client, {"query": "Max Cooper - Hope", "videoId": "DUsUQCrXYYY"}, lookups)
        b = ytm.resolve_entry(client, "DUsUQCrXYYY", lookups)
        self.assertEqual((a["query"], b["query"]), ("Max Cooper - Hope", None))  # separate copies
        self.assertIsNone(ytm.resolve_entry(client, "ZGnWdL09Buk", lookups))
        self.assertEqual(client.calls, [])

    def test_pinned_ids_skips_queries_and_invalid_entries(self):
        self.assertEqual(ytm.pinned_ids(["A - B", "DUsUQCrXYYY", {"qurey": "x"}, {"videoId": "ZGnWdL09Buk"}, 3]),
                         ["DUsUQCrXYYY", "ZGnWdL09Buk"])

    def test_progress_counts_long_jobs_only(self):
        for total, want in ((3, ""), (30, "x: 25/30\nx: 30/30\n")):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                tick = ytm.progress("x", total)
                for _ in range(total):
                    tick()
            self.assertEqual(err.getvalue(), want)

    def test_entry_validation(self):
        self.assertEqual(ytm.normalize_entry("A - B")["query"], "A - B")
        self.assertEqual(ytm.normalize_entry({"query": "A - B", "duration": "4:39"})["duration"], 279)
        with self.assertRaises(ValueError):
            ytm.normalize_entry({"qurey": "A - B"})
        with self.assertRaises(ValueError):
            ytm.normalize_entry({})


if __name__ == "__main__":
    unittest.main()
