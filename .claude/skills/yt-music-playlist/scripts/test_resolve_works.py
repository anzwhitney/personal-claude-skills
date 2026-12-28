"""resolve_works.py against a fake ytmusicapi client
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import resolve_works
import ytm
from test_classical_works import SUMMER, VIVALDI


class FakeClient:
    def __init__(self, fail=()):
        self.fail, self.searches = fail, []

    def search(self, query, filter=None, limit=20):
        self.searches.append((query, filter))
        if query in self.fail:
            raise ConnectionError("offline")
        return [{"browseId": "MPREb1", "title": "Vivaldi: Le Quattro Stagioni", "year": "2018",
                 "artists": [{"name": a} for a in VIVALDI]}] if "Stagioni" in query else []

    def get_album(self, browse_id):
        return {"title": "Vivaldi: Le Quattro Stagioni", "tracks": [
            {"videoId": "hGbq9uLCGT0", "title": SUMMER, "artists": [{"name": a} for a in VIVALDI], "duration_seconds": 130},
            {"videoId": "DTUp7KpOm8o", "title": 'Violin Concerto in E Major, Op. 8 No. 1, RV 269: I. Allegro',
             "artists": [{"name": a} for a in VIVALDI], "duration_seconds": 200}]}


class TempCacheCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        self.addCleanup(lambda: (setattr(ytm, "CATALOG_CACHE_FILE", orig[0]), setattr(ytm, "STATE_DIR", orig[1])))
        ytm.STATE_DIR, ytm.CATALOG_CACHE_FILE = self.dir, self.dir / "catalog-cache.json"


class ResolveWorksTest(TempCacheCase):
    def resolve(self, client, works):
        path = self.dir / "works.json"
        path.write_text(json.dumps(works))
        with contextlib.redirect_stderr(io.StringIO()):
            return resolve_works.resolve_works(client, resolve_works.load_works(str(path)))

    def test_each_status(self):
        base = {"composer": "Antonio Vivaldi", "performers": "Rachel Podger", "album": "Le Quattro Stagioni"}
        client = FakeClient(fail={"Offline Rachel Podger"})
        got = self.resolve(client, [
            {**base, "work": "Concerto, RV 315"}, {**base, "work": "Concerto, RV 580"},
            {**base, "work": "Concerto, RV 315", "album": "Something Else"},
            {**base, "work": "Concerto, RV 315", "album": "Offline"}])
        self.assertEqual([r["status"] for r in got], ["ok", "no-track", "no-album", "error"])
        self.assertEqual([t["videoId"] for t in got[0]["tracks"]], ["hGbq9uLCGT0"])
        self.assertEqual(got[0]["tracks"][0]["query"], f"Rachel Podger - {SUMMER}")
        self.assertEqual(len(client.searches), 3)  # the shared album is searched for once

    def test_bad_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "entry 1"):
            self.resolve(FakeClient(), [{"work": "no album"}])


class AlbumCacheTest(TempCacheCase):
    def cache(self):
        return json.loads(ytm.CATALOG_CACHE_FILE.read_text())

    def test_keeps_what_another_script_saved_meanwhile(self):
        class Meanwhile(FakeClient):
            def get_album(self, browse_id):
                ytm.CATALOG_CACHE_FILE.write_text(json.dumps(
                    {"artists": {"UC1": {"fetched": 5, "releases": []}}, "albums": {"other": {"title": "x", "tracks": []}}}))
                return super().get_album(browse_id)
        ytm.album_tracklists(Meanwhile(), ["mine"])
        self.assertEqual(set(self.cache()["albums"]), {"mine", "other"})
        self.assertIn("UC1", self.cache()["artists"])
        self.assertEqual([p.name for p in self.dir.iterdir()], ["catalog-cache.json"])

    def test_saves_as_it_goes(self):
        class Dies(FakeClient):
            def get_album(self, browse_id):
                if browse_id == "3":
                    raise KeyboardInterrupt
                return {"title": "x", "tracks": [{"title": "Gone", "videoId": None}]}
        with mock.patch.object(ytm, "ALBUMS_PER_SAVE", 2), self.assertRaises(KeyboardInterrupt), \
                contextlib.redirect_stderr(io.StringIO()):
            ytm.album_tracklists(Dies(), ["1", "2", "3"])
        self.assertEqual(self.cache()["albums"]["1"], {"title": "x", "tracks": []})


if __name__ == "__main__":
    unittest.main()
