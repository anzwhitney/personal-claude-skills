"""Album-first matching of listed works, against titles seen live on YouTube
Music (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import resolve_works
import ytm
from works import album_match, match_work, work_ids

VIVALDI = ["Rachel Podger", "Brecon Baroque", "Antonio Vivaldi"]
SUMMER = 'Violin Concerto in G Minor, Op. 8 No. 2, RV 315 "L\'estate": II. Adagio e piano - Presto e forte'


class WorkIdsTest(unittest.TestCase):
    def test_catalogue_numbers(self):
        for title, want in {
            "Cello Suite No. 1 in G Major, BWV 1007: I. Prélude": {"bwv": {"1007"}},
            "Suite No. 2 in D, HWV 349: 1. Allegro": {"hwv": {"349"}},  # not "349:1"
            "Quartet in G Major, TWV 43:G2: I. Largo": {"twv": {"43:g2"}},
            "Sonata in E-Flat Major, Hob. XVI:52: II. Adagio": {"hob": {"xvi:52"}},
            "Keyboard Sonata in D Major, Kk. 119": {"k": {"119"}},
            "Sonata in B minor, K. 87": {"k": {"87"}},
            "Piano Sonata in B-Flat Major, D 960": {"d": {"960"}},
            "Suite in D 2. Air": {},
            "Canon in D": {},
        }.items():
            self.assertEqual(work_ids(title)["catalogue"], want, title)

    def test_opus_and_numbers(self):
        def got(title):
            ids = work_ids(title)
            return ids["opus"], ids["opus_number"], ids["title_number"]

        self.assertEqual(got("Concerto grosso in D Major, Op. 6, No. 1: I. Largo"), (6, 1, None))
        self.assertEqual(got("Concerto No. 3, Op. 8/2"), (8, 2, 3))
        self.assertEqual(got("Symphony No. 5, Op. 67"), (67, None, 5))

    def test_keys(self):
        for title, want in {"Sonata in B-flat minor": ("bb", "minor"), "Partita in F-Sharp Minor": ("f#", "minor"),
                            "Suite in D, HWV 349": ("d", None), "Concerto in G Major, RV 1": ("g", "major"),
                            "In a Landscape": None, "In A Landscape": None, "Songs in e": None}.items():
            self.assertEqual(work_ids(title)["key"], want, title)


class MatchWorkTest(unittest.TestCase):
    def match(self, work, composer, title, artists):
        return match_work(work, composer, {"title": title, "artists": artists})[0]

    def test_same_catalogue_number(self):
        self.assertEqual(self.match("Concerto in G minor, RV 315 'Summer'", "Antonio Vivaldi", SUMMER, VIVALDI), "ok")

    def test_conflicts_rule_a_track_out(self):
        for work in ("Concerto in G minor, RV 316", "Violin Concerto in G minor, Op. 8 No. 3",
                     "Violin Concerto in G minor, Op. 4", "Violin Concerto in E"):
            self.assertEqual(self.match(work, "Antonio Vivaldi", SUMMER, VIVALDI), "no", work)

    def test_opus_number_written_either_way(self):
        title, artists = 'Corelli: Concerto grosso in G Minor, Op. 6 No. 8: II. Allegro', ["Arcangelo Corelli"]
        self.assertEqual(self.match("Concerto Grosso No. 8, Op. 6", "Arcangelo Corelli", title, artists), "ok")
        self.assertEqual(self.match("Concerto Grosso No. 4, Op. 6", "Arcangelo Corelli", title, artists), "no")

    def test_words_alone_need_a_check(self):
        title = "Pachelbel: Canon and Gigue in D Major, P. 37"
        self.assertEqual(self.match("Canon in D", "Johann Pachelbel", title, ["Academy of Ancient Music"]), "check")
        self.assertEqual(self.match("Chaconne in F minor", "Johann Pachelbel", title, []), "no")

    def test_wrong_composer_is_not_ok(self):
        work, title = "Sonata in C, Op. 1 No. 2", "Sonata in C Major, Op. 1 No. 2: I. Allegro"
        self.assertEqual(self.match(work, "J.S. Bach", title, ["Johann Sebastian Bach"]), "ok")
        self.assertEqual(self.match(work, "J.S. Bach", title, ["Johann Christian Bach"]), "check")
        self.assertEqual(self.match(work, "J.S. Bach", title, ["Someone Else"]), "check")


class AlbumMatchTest(unittest.TestCase):
    def match(self, album, performers, title, artists):
        return album_match(album, performers, {"title": title, "artists": artists})

    def test_same_album_retitled(self):
        self.assertTrue(self.match("Le Quattro Stagioni", ["Rachel Podger"], "Vivaldi: Le Quattro Stagioni", VIVALDI))
        self.assertTrue(self.match("Tafelmusik", ["Musica Antiqua Koln"], "Telemann: Tafelmusik (Trios und Quartette)",
                                   ["Musica Antiqua Köln"]))
        self.assertTrue(self.match("Bach: Unaccompanied Cello Suites", ["Yo-Yo Ma"],
                                   "Bach: Unaccompanied Cello Suites (Remastered)", ["Yo-Yo Ma"]))

    def test_other_volume_performer_or_album(self):
        self.assertFalse(self.match("Bach: Cantatas, Vol. 2", ["X Y"], "Bach: Cantatas, Vol. 3", ["X Y"]))
        self.assertFalse(self.match("Bach: Cantatas, Vol. 2", ["X Y"], "Bach: Cantatas", ["X Y"]))
        self.assertFalse(self.match("Le Quattro Stagioni", ["Janine Jansen"], "Vivaldi: Le Quattro Stagioni", VIVALDI))
        self.assertFalse(self.match("Bach", ["Yo-Yo Ma"], "Yo-Yo Ma Plays Bach", ["Yo-Yo Ma"]))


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


class ResolveWorksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        self.addCleanup(lambda: (setattr(ytm, "CATALOG_CACHE_FILE", orig[0]), setattr(ytm, "STATE_DIR", orig[1])))
        ytm.STATE_DIR, ytm.CATALOG_CACHE_FILE = self.dir, self.dir / "catalog-cache.json"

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


if __name__ == "__main__":
    unittest.main()
