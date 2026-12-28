"""Album-first matching of listed works, against titles seen live on YouTube
Music (run: python3 -m unittest discover scripts)."""
import unittest

from classical_works import album_match, match_work, work_ids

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

    def test_catalogue_range(self):
        for title, want in {"Water Music, HWV 348-350": {"hwv": {"348", "349", "350"}}, "Suite, HWV 349-1": {},
                            "Sonata, K. 3-4. Allegro": {}}.items():
            self.assertEqual(work_ids(title)["range"], want, title)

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

    def test_range_of_works(self):
        for n, want in ((348, "ok"), (350, "ok"), (351, "no")):
            self.assertEqual(self.match("Water Music, HWV 348-350", "Handel", f"Water Music, HWV {n}: I. Allegro",
                                        ["Handel"]), want, n)
        self.assertEqual(self.match("Brandenburg Concerto in F, BWV 1047", "J.S. Bach", "Brandenburg Concertos, "
                                    "BWV 1046-1051: Concerto No. 1 in F Major: I. Allegro", ["J.S. Bach"]), "no")

    def test_numbered_part_of_a_catalogue_number(self):
        def bach(work):
            return self.match(work, "J.S. Bach", "Wachet auf, BWV 140: No. 1, Chorus", ["Johann Sebastian Bach"])
        self.assertEqual(bach("Cantata No. 140, BWV 140"), "ok")
        self.assertEqual(bach("Wachet auf, BWV 140"), "ok")
        self.assertEqual(self.match("Water Music Suite No. 1, HWV 348", "G.F. Handel", "Water Music, HWV 348: No. 3, Air",
                                    ["George Frideric Handel"]), "check")
        self.assertEqual(self.match("Impromptu No. 3 in G-flat, D 899", "Schubert", "Impromptus, D 899: No. 1 in C Minor",
                                    ["Franz Schubert"]), "no")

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
        self.assertEqual(self.match(work, "J.S. Bach", title, ["Johann Christian Bach", "Bach Collegium Japan"]), "check")
        self.assertEqual(self.match(work, "J.S. Bach", f"C.P.E. Bach: {title}", ["Someone Else"]), "check")
        self.assertEqual(self.match(work, "J.S. Bach", f"Bach: {title}", ["Carl Philipp Emanuel Bach"]), "check")
        for prefix in ("Bach", "J.S. Bach", "J. S. Bach", "Bach, J.S.", "Johann Sebastian Bach"):
            self.assertEqual(self.match(work, "J.S. Bach", f"{prefix}: {title}", ["Bach Collegium Japan"]), "ok", prefix)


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


if __name__ == "__main__":
    unittest.main()
