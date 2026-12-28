"""resolve_works.py against a fake ytmusicapi client
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import sys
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

    def test_closest_title_comes_first(self):
        class Client(FakeClient):
            def search(self, query, filter=None, limit=20):
                return [{"browseId": t, "title": t, "artists": [{"name": "Yo-Yo Ma"}]}
                        for t in ("Six Evolutions - Bach: Cello Suites", "Bach: Cello Suites")]
        self.assertEqual(resolve_works.find_albums(Client(), "Bach: Cello Suites", ["Yo-Yo Ma"])[0]["title"], "Bach: Cello Suites")

    def test_bad_input_is_rejected(self):
        ok = {"work": "Concerto, RV 315", "album": "Le Quattro Stagioni"}
        for entry in ({"work": "no album"}, {**ok, "composer": 7}, {**ok, "performers": [7]}, {**ok, "performers": 7}):
            with self.subTest(entry), self.assertRaisesRegex(ValueError, "entry 1"):
                self.resolve(FakeClient(), [entry])

    def test_no_performer_is_never_ok(self):
        for performers in ([], "-", ["", "-"]):
            with self.subTest(performers):
                got = self.resolve(FakeClient(), [
                    {"work": "Concerto, RV 315", "performers": performers, "album": "Le Quattro Stagioni"}])[0]
                self.assertEqual(got["status"], "check")
                self.assertIn("no performers", got["note"])

    def test_unwritable_out_fails_before_searching(self):
        works = self.dir / "works.json"
        works.write_text("[]")
        for out in (self.dir, self.dir / "missing" / "out.json"):
            with self.subTest(out), mock.patch.object(sys, "argv", ["x", str(works), "--out", str(out)]), \
                    mock.patch.object(ytm, "get_reader") as reader, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    resolve_works.main()
                reader.assert_not_called()


def track(title, video_id="hGbq9uLCGT0"):
    return {"videoId": video_id, "title": title, "artists": [{"name": "Rachel Podger"}, {"name": "Vivaldi"}]}


class PickTracksTest(unittest.TestCase):
    WORK = {"work": "Violin Concerto in G minor, RV 315", "composer": "Vivaldi", "performers": ["Rachel Podger"]}

    def pick(self, *tracklists, **work):
        """One album per tracklist; None is an album that couldn't be read."""
        albums = [{"browseId": str(n), "title": f"Album {n}", "artists": ["Rachel Podger"]} for n in range(len(tracklists))]
        return resolve_works.pick_tracks({**self.WORK, **work}, albums, {str(n): {"unavailable": [], **t} for n, t in enumerate(tracklists) if t})

    def test_every_number_in_a_range_must_be_found(self):
        suites = [track(f"Water Music, HWV {n}: I. Allegro") for n in (348, 349, 350)]
        work = {"work": "Water Music, HWV 348-350", "composer": None}
        self.assertNotIn("HWV", self.pick({"tracks": suites}, **work)["note"])
        got = self.pick({"tracks": suites[:1]}, **work)
        self.assertEqual(got["status"], "check")
        self.assertIn("no playable track found for HWV 349, HWV 350", got["note"])
        both = self.pick({"tracks": [track("Sonata, K. 331: I. Andante")]}, work="Sonata, K. 331 (K. 300i)")
        self.assertEqual(both["status"], "ok", "two numbers for one piece")

    def test_unread_album_is_an_error_or_needs_checking(self):
        other = {"tracks": [track("Cello Suite, BWV 1007")]}
        got = self.pick(None, other)
        self.assertEqual(got["status"], "error")
        self.assertIn("Album 0", got["note"])
        self.assertEqual(self.pick(other)["status"], "no-track")
        got = self.pick(None, {"tracks": [track("Concerto, RV 315: I. Allegro")]})
        self.assertEqual((got["status"], got["note"]), ("check", "couldn't read another album: Album 0"))

    def test_movements_that_do_not_name_the_work_are_kept_for_checking(self):
        got = self.pick({"tracks": [
            track("Concerto, RV 315: I. Allegro"), track("II. Largo"), track("III. Presto"),
            track("Concerto, RV 269: I. Allegro"), track("II. Largo")]})
        self.assertEqual(got["status"], "check")
        self.assertEqual([t["status"] for t in got["tracks"]], ["ok", "check", "check"])

    def test_unavailable_movement_needs_checking(self):
        one, note = [track("Concerto, RV 315: I. Allegro")], "can't be played: "
        for title in ("Concerto, RV 315: II. Largo", "II. Largo", "Largo"):
            with self.subTest(title):
                got = self.pick({"tracks": one, "unavailable": [{"title": title, "after": 1}]})
                self.assertEqual((got["status"], got["note"]), ("check", note + title))
        self.assertEqual(self.pick({"tracks": one, "unavailable": [{"title": "Concerto, RV 269: II. Largo", "after": 1}]})["status"], "ok")
        got = self.pick({"tracks": [], "unavailable": [{"title": "Concerto, RV 315: II. Largo", "after": 0}]})
        self.assertEqual((got["status"], got["note"]), ("no-track", note + "Concerto, RV 315: II. Largo"))

    def test_movements_after_an_unavailable_first_one(self):
        got = self.pick({"tracks": [track("II. Largo"), track("III. Presto")],
                         "unavailable": [{"title": "Concerto, RV 315: I. Allegro", "after": 0}]})
        self.assertEqual((got["status"], len(got["tracks"])), ("check", 2))

    def test_what_counts_as_a_later_movement(self):
        for title, expected in (("Allemande", True), ("II - Largo", True), ("Allegro ma non troppo", True),
                                ("Menuet I & II", True), ("IV. Storm", True), ("2. Ave Maria", False), ("I. Allegro", False),
                                ("Ave Maria", False), ("II. Largo, RV 269", False)):
            with self.subTest(title):
                self.assertEqual(resolve_works._is_later_movement(title), expected)

    def test_excerpt_does_not_beat_the_full_album(self):
        full = {"tracks": [track(f"Concerto, RV 315: {m}") for m in ("I. Allegro", "II. Largo", "III. Presto")]}
        got = self.pick({"tracks": [track("Concerto, RV 315: III. Presto")]}, full)
        self.assertEqual((got["status"], len(got["tracks"])), ("ok", 3))

    def test_fully_matched_album_beats_one_with_doubtful_extras(self):
        named = {"tracks": [track(f"Concerto, RV 315: {m}") for m in ("I. Allegro", "II. Largo", "III. Presto")]}
        extras = {"tracks": [track("Concerto, RV 315: I. Allegro"), track("II. Largo"), track("III. Presto"), track("Sarabande")]}
        self.assertEqual(self.pick(extras, named)["matched_album"]["title"], "Album 1")

    def test_playable_album_beats_one_with_unplayable_movements(self):
        playable = {"tracks": [track("Concerto, RV 315: I. Allegro"), track("Concerto, RV 315: II. Largo - III. Presto")]}
        gone = {"tracks": [track("Concerto, RV 315: I. Allegro")],
                "unavailable": [{"title": f"Concerto, RV 315: {m}", "after": 1} for m in ("II. Largo", "III. Presto")]}
        got = self.pick(gone, playable)
        self.assertEqual((got["status"], got["matched_album"]["title"]), ("check", "Album 1"))

    def test_part_of_a_work_is_flagged_when_another_album_has_more(self):
        part = {"tracks": [track("Concerto, RV 315: II. Largo"), track("Concerto, RV 315: III. Presto")]}
        titles = ("Concerto, RV 315: I. Allegro", "II. Largo", "III. Presto")
        for name, more in (("unplayable", {"tracks": [], "unavailable": [{"title": t, "after": 0} for t in titles]}),
                           ("named once", {"tracks": [track(t) for t in titles]})):
            with self.subTest(name):
                got = self.pick(more, part)
                self.assertEqual((got["status"], got["matched_album"]["title"]), ("check", "Album 1"))
                self.assertIn("another album has 3 tracks", got["note"])

    def test_no_composer_is_never_ok(self):
        got = self.pick({"tracks": [track("Concerto, RV 315: I. Allegro")]}, composer="-")
        self.assertEqual(got["status"], "check")

    def test_complete_album_beats_an_earlier_partial_one(self):
        whole = {"tracks": [track("Concerto, RV 315: I. Allegro"), track("Concerto, RV 315: II. Largo")]}
        partial = {"tracks": [track("Concerto, RV 315: I. Allegro"), track("II. Largo")]}
        got = self.pick(partial, whole)
        self.assertEqual((got["status"], got["matched_album"]["title"]), ("ok", "Album 1"))


class AlbumCacheTest(TempCacheCase):
    def cache(self):
        return json.loads(ytm.CATALOG_CACHE_FILE.read_text())

    def test_keeps_what_another_script_saved_meanwhile(self):
        class Meanwhile(FakeClient):
            def get_album(self, browse_id):
                ytm.CATALOG_CACHE_FILE.write_text(json.dumps(
                    {"artists": {"UC1": {"fetched": 5, "releases": []}}, "albums": {"other": {"title": "x", "tracks": [], "unavailable": []}}}))
                return super().get_album(browse_id)
        ytm.album_tracklists(Meanwhile(), ["mine"])
        self.assertEqual(set(self.cache()["albums"]), {"mine", "other"})
        self.assertIn("UC1", self.cache()["artists"])
        self.assertEqual([p.name for p in self.dir.iterdir()], ["catalog-cache.json"])

    def test_saves_as_it_goes_and_notes_unavailable_tracks(self):
        class Dies(FakeClient):
            def get_album(self, browse_id):
                if browse_id == "3":
                    raise KeyboardInterrupt
                return {"title": "x", "tracks": [{"title": "Gone", "videoId": None}]}
        with mock.patch.object(ytm, "ALBUMS_PER_SAVE", 2), self.assertRaises(KeyboardInterrupt), \
                contextlib.redirect_stderr(io.StringIO()):
            ytm.album_tracklists(Dies(), ["1", "2", "3"])
        self.assertEqual(self.cache()["albums"]["1"], {"title": "x", "tracks": [], "unavailable": [{"title": "Gone", "after": 0}]})

    def test_refetches_entries_without_unavailable_tracks(self):
        ytm.CATALOG_CACHE_FILE.write_text(json.dumps({"artists": {}, "albums": {"old": {"title": "x", "tracks": []}}}))
        self.assertEqual(len(ytm.album_tracklists(FakeClient(), ["old"])["old"]["tracks"]), 2)

    def test_old_entry_that_cannot_be_refetched_is_left_out(self):
        class Offline(FakeClient):
            def get_album(self, browse_id):
                raise ConnectionError("offline")
        ytm.CATALOG_CACHE_FILE.write_text(json.dumps({"artists": {}, "albums": {"old": {"title": "x", "tracks": []}}}))
        self.assertEqual(ytm.album_tracklists(Offline(), ["old"]), {})


if __name__ == "__main__":
    unittest.main()
