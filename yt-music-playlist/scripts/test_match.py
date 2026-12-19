"""Unit tests for match.py, using real search results observed on 2026-10-23
as fixtures (run: python3 -m unittest discover scripts)."""
import unittest

from match import ambiguity_note, fold, match_track, parse_duration, parse_title, rank_candidates


def c(vid, artists, title, album=None, dur=None, filt="songs"):
    return {"videoId": vid, "artists": artists, "artist": artists[0], "title": title,
            "album": album, "duration_seconds": dur, "matched_filter": filt}


def best(query, cands, **kw):
    return rank_candidates(query, [dict(x) for x in cands], **kw)[0]


class Normalization(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(fold("Zoë Keating"), "zoe keating")
        self.assertEqual(fold("Penguin Café Orchestra"), "penguin cafe orchestra")
        self.assertEqual(fold("Simon & Garfunkel"), "simon and garfunkel")

    def test_parse_title_strips_descriptors(self):
        self.assertEqual(parse_title("Perpetuum Mobile (2008 Digital Remaster)"), ({"perpetuum mobile"}, set()))
        self.assertEqual(parse_title("Repetition (feat. James Yorkston)")[0], {"repetition"})
        self.assertEqual(parse_title("Song - Remastered 2011")[0], {"song"})
        self.assertEqual(parse_title("Repetition (Edit)")[1], {"edit"})
        self.assertEqual(parse_title("Track (Original Mix)")[1], set())

    def test_parse_title_dash_alternatives(self):
        cores, tags = parse_title("サザン・ジュークボックス・ミュージック (ライヴ) - Southern Jukebox Music "
                                  "(Live From The Royal Festival Hall,United Kingdom/1987 / 2008 Digital Remaster)")
        self.assertIn("southern jukebox music", cores)
        self.assertEqual(tags, {"live"})

    def test_parse_duration(self):
        self.assertEqual(parse_duration("4:39"), 279)
        self.assertEqual(parse_duration(279), 279)
        self.assertIsNone(parse_duration(None))


PULSE = [
    c("W-1-lcpWnyA", ["Max Cooper"], "Peace Exists Here", "On Being", 278),
    c("pDt7S9zGisA", ["Max Cooper"], "Resynthesis", "World Passing By", 324),
    c("BRLxaKHKB_I", ["Max Cooper"], "Pulse At The Centre Of Being", "Exotic Contents / Pulse at the Centre of Being", 254),
]
PCO = [
    c("IbCrLjWG0rU", ["Penguin Cafe Orchestra"], "Southern Jukebox Music (2008 Digital Remaster)", "Signs Of Life", 279),
    c("HC4N6TB21bM", ["Penguin Cafe Orchestra"], "サザン・ジュークボックス・ミュージック (ライヴ) - Southern Jukebox Music (Live From The Royal Festival Hall,United Kingdom/1987 / 2008 Digital Remaster)", "When In Rome...", 294),
    c("-btzfQar2PA", ["Penguin Cafe Orchestra"], "Perpetuum Mobile (2008 Digital Remaster)", "Signs Of Life", 268),
]
SJM = [
    c("ux9qvf99GpY", ["Penguin Cafe Orchestra"], "Southern Jukebox Music", "Concert Program", 311),
    PCO[1],
    PCO[0],
    c("Vu8TUDB6Rpc", ["HAAS (a.k.a. 高野寛)"], "Southern Jukebox Music", "PENGUIN CAFE ORCHESTRA-tribute-", 281),
]
FOUR = [
    c("sv3X1tVJB6A", ["Max Cooper"], "Four Tone Reflections", "Chromos", 756),
    c("DUsUQCrXYYY", ["Max Cooper"], "Four Tones Reflected", "Feeling Is Structure", 429),
]
SPLASH = [
    c("2IJe37SS2X8", ["Yosi Horikawa"], "In the Wind", "Spaces", 273),
    c("gzNnja-U_JY", ["Yosi Horikawa"], "Splash", "Vapor", 246),
]
LOST = [
    c("40OAsTtdS3o", ["Dermot Kennedy"], "Lost", "Without Fear", 225),
    c("BmFtn9E0frs", ["Zoë Keating"], "Tetrishead", "One Cello X 16: Natoma", 460),
]


class Ranking(unittest.TestCase):
    def test_exact_title_beats_top_hit(self):
        self.assertEqual(best("Max Cooper - Pulse At The Centre Of Being", PULSE)["videoId"], "BRLxaKHKB_I")
        self.assertEqual(best("Penguin Cafe Orchestra - Perpetuum Mobile", PCO)["videoId"], "-btzfQar2PA")
        self.assertEqual(best("Max Cooper - Four Tones Reflected", FOUR)["videoId"], "DUsUQCrXYYY")
        self.assertEqual(best("Yosi Horikawa - Splash", SPLASH)["videoId"], "gzNnja-U_JY")

    def test_similar_title_is_mismatch(self):
        m = match_track("Max Cooper - Four Tones Reflected", FOUR[0])
        self.assertEqual(m["status"], "mismatch")

    def test_other_title_same_artist_is_mismatch(self):
        top = best("Max Cooper - Let There Be", PULSE[:2])
        self.assertEqual(top["match"]["status"], "mismatch")

    def test_wrong_artist_is_mismatch(self):
        top = best("Zoe Keating - Lost", LOST)
        self.assertEqual(top["match"]["status"], "mismatch")

    def test_accent_folded_artist_matches(self):
        m = match_track("Zoe Keating - Tetrishead", LOST[1])
        self.assertEqual(m["status"], "ok")

    def test_album_words_in_query(self):
        cand = c("35kecoRalfg", ["Max Cooper"], "Pulse At The Centre Of Being", "Unspoken Words", 254)
        self.assertEqual(match_track("Max Cooper - Pulse At The Centre Of Being Unspoken Words", cand)["status"], "ok")

    def test_secondary_artist_credit_is_noted(self):
        cand = c("qI4YPXOXIwI", ["Daisuke Tanabe", "Yosi Horikawa"], "Silvery Ripples", "A TROUT IN THE MILK", 185)
        m = match_track("Yosi Horikawa - Silvery Ripples", cand)
        self.assertEqual(m["status"], "ok")
        self.assertTrue(any("primary artist" in n for n in m["notes"]))

    def test_variant_and_cover_rejected(self):
        ranked = rank_candidates("Penguin Cafe Orchestra - Southern Jukebox Music", [dict(x) for x in SJM])
        self.assertIn(ranked[0]["videoId"], {"ux9qvf99GpY", "IbCrLjWG0rU"})
        haas = next(x for x in ranked if x["videoId"] == "Vu8TUDB6Rpc")
        self.assertEqual(haas["match"]["status"], "mismatch")
        live = next(x for x in ranked if x["videoId"] == "HC4N6TB21bM")
        self.assertEqual(live["match"]["status"], "mismatch")
        self.assertEqual(match_track("Penguin Cafe Orchestra - Southern Jukebox Music (Live)", live)["status"], "ok")
        self.assertIn("differ in length", ambiguity_note(ranked))

    def test_duration_hint_disambiguates(self):
        top = best("Penguin Cafe Orchestra - Southern Jukebox Music", SJM, duration_hint=279)
        self.assertEqual(top["videoId"], "IbCrLjWG0rU")
        self.assertEqual(top["match"]["status"], "ok")

    def test_album_hint(self):
        top = best("Penguin Cafe Orchestra - Southern Jukebox Music", SJM, album_hint="Signs of Life")
        self.assertEqual(top["videoId"], "IbCrLjWG0rU")
        self.assertEqual(match_track("Penguin Cafe Orchestra - Southern Jukebox Music", SJM[0],
                                     album_hint="Signs of Life")["status"], "mismatch")

    def test_requested_version_missing_is_mismatch(self):
        m = match_track("Max Cooper - Repetition (Edit)", c("x", ["Max Cooper"], "Repetition"))
        self.assertEqual(m["status"], "mismatch")

    def test_close_spelling(self):
        m = match_track("Max Cooper - Pulse At The Center Of Being", PULSE[2])
        self.assertEqual(m["status"], "close")

    def test_video_topic_artist(self):
        m = match_track("Max Cooper - Hope", c("v", ["Max Cooper - Topic"], "Hope (Official Video)", filt="videos"))
        self.assertEqual(m["status"], "ok")



class FeedbackCases(unittest.TestCase):
    """Query/result pairs from sessions' usage feedback (2026-12-03, 2026-12-15)."""

    def status(self, query, cand):
        return match_track(query, cand)["status"]

    def test_wrong_top_hits_are_mismatches(self):
        for query, artists, title in [
            ("Max Cooper - Pulse At The Centre Of Being", ["Max Cooper"], "Repetition (feat. James Yorkston)"),
            ("Max Richter - Richter: Autumn 1 (2022)", ["Max Richter"], "Elena & Lila"),
            ("Fireplace Studio - Calm Campfires Sounds", ["Fireplace Studio"], "Burning Campfires Sound"),
            ("Angèle Dubeau - Autumn Music 2", ["Angèle Dubeau"], "The Journey, not the Destination"),
            ("Max Cooper - Penrose Tiling", ["Max Cooper"], "Perpetual Motion"),
            ("Rainfall Keys - Thunderstorm Piano IV", ["The Cranberries"], "Zombie"),
            ("Springy Sensations - Rain and Thunder (Piano Music)", ["Cardi B", "Megan Thee Stallion"], "WAP"),
            ("Rainfall Keys - Thunderstorm Piano II", ["Toto"], "Africa"),
            ("Echo Collective - From Last Night's Rain", ["Slumber Echo"], "Harmonic Rain Slumber Echo"),
            ("Tibetan Eclipse - Thunderstorm Rhythm", ["Tibetan Eclipse"], "Thunder Bliss"),
            ("Tibetan Eclipse Thunder Bliss", ["Tibetan Eclipse"], "Thunderstorm Rhythm"),
            ("Gas - Pop 1", ["Lady Gaga"], "Poker Face"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.status(query, c("x", artists, title)), "mismatch")

    def test_hour_long_upload_is_a_variant(self):
        flame = c("f", ["Fireplace Studio"], "Crackling Flame Sound (1 Hour)", dur=3600)
        self.assertEqual(self.status("Crackling Flame Sound", flame), "mismatch")
        self.assertEqual(self.status("Crackling Flame Sound (1 Hour)", flame), "ok")
        self.assertEqual(parse_title("Rain - 10 Hours Loop")[1], {"10 hour", "loop"})

    def test_numbered_titles_must_agree(self):
        two = c("p2", ["Rainfall Keys"], "Thunderstorm Piano II", dur=180)
        m = match_track("Rainfall Keys - Thunderstorm Piano IV", two)
        self.assertEqual(m["status"], "mismatch")
        self.assertIn("number differs", m["problems"][0])
        self.assertEqual(self.status("Rainfall Keys - Thunderstorm Piano 2", two), "close")
        one = c("a1", ["Angèle Dubeau"], "Autumn Music 1")
        self.assertEqual(self.status("Angele Dubeau - Autumn Music 2", one), "mismatch")
        self.assertEqual(self.status("Angele Dubeau - Autumn Music 1", one), "ok")

    def test_composer_prefix(self):
        autumn = c("r1", ["Max Richter"], "Richter: Autumn 1 (2022)", "The New Four Seasons", 150)
        self.assertEqual(self.status("Max Richter - Autumn 1", autumn), "ok")
        self.assertEqual(self.status("Max Richter - Richter: Autumn 1 (2022)", autumn), "ok")
        vivaldi = c("v1", ["Max Richter"], "Vivaldi: Autumn 1")
        self.assertEqual(self.status("Max Richter - Autumn 1", vivaldi), "mismatch")

    def test_movement_number(self):
        brk = c("b3", ["Algal Bloom"], "III. Break", "Break Interval Music", 300)
        self.assertEqual(self.status("Algal Bloom - Break", brk), "ok")
        self.assertEqual(self.status("Algal Bloom - III. Break", brk), "ok")
        self.assertEqual(self.status("Algal Bloom - II. Break", brk), "mismatch")

    # Queries without " - ": what sessions fell back to when dashed ones resolved wrongly.
    def test_dashless_artist_and_title(self):
        piece = c("mp", ["Max Cooper"], "The Missing Piece", "Unspoken Words", 330)
        motion = c("pm", ["Max Cooper"], "Perpetual Motion (Edit)", "Unspoken Words", 240)
        self.assertEqual(self.status("Max Cooper The Missing Piece", piece), "ok")
        self.assertEqual(self.status("Max Cooper The Missing Piece", motion), "mismatch")
        self.assertEqual(best("Max Cooper The Missing Piece", [motion, piece])["videoId"], "mp")

    def test_dashless_with_album_words(self):
        brk = c("b3", ["Algal Bloom"], "III. Break", "Break Interval Music", 300)
        self.assertEqual(self.status("Algal Bloom Break Interval Music", brk), "ok")
        penrose = c("pt", ["Max Cooper"], "Penrose Tiling", "Unspoken Words", 380)
        self.assertEqual(self.status("Max Cooper Penrose Tiling Unspoken Words", penrose), "ok")
        self.assertEqual(self.status("Max Cooper Penrose Tiling", penrose), "ok")

    def test_dashless_similar_artist_rejected(self):
        red_tide = c("rt", ["Algae Bloom"], "Red Tide", "Red Tide", 420)
        self.assertEqual(self.status("Algal Bloom III. Break", red_tide), "mismatch")
        self.assertEqual(self.status("Algae Bloom Break", c("b", ["Algal Bloom"], "Break")), "mismatch")

    def test_dashless_unexplained_words_are_close(self):
        pop = c("gp", ["Gas"], "Pop 1", "Pop", 600)
        m = match_track("Wolfgang Voigt Gas Pop 1", pop)
        self.assertEqual(m["status"], "close")
        self.assertTrue(any("doesn't explain" in n for n in m["notes"]))
        gaga = c("lg", ["Lady Gaga"], "Pop 1", None, 200)  # same title, other artist
        self.assertEqual(self.status("Wolfgang Voigt Gas Pop 1", gaga), "mismatch")

    def test_dashless_title_only_needs_the_whole_query(self):
        penrose = c("pt", ["Max Cooper"], "Penrose Tiling", "Unspoken Words", 380)
        self.assertEqual(self.status("Penrose Tiling", penrose), "ok")
        self.assertEqual(self.status("Rain Penrose Tiling", penrose), "mismatch")
        origins = c("or", ["Max Cooper"], "Origins (Live at the Acropolis)")
        self.assertEqual(self.status("Penrose Tiling", origins), "mismatch")

    def test_dashless_version_words(self):
        live = c("lv", ["Max Cooper"], "Origins (Live at the Acropolis)")
        self.assertEqual(self.status("Max Cooper Origins", live), "mismatch")
        self.assertEqual(self.status("Max Cooper Origins Live", live), "ok")


class LiveCaptured(unittest.TestCase):
    """Real search/catalog results captured live on 2026-12-17 for the
    feedback's queries (titles, artists and albums exactly as returned)."""

    pulse = c("BRLxaKHKB_I", ["Max Cooper"], "Pulse At The Centre Of Being",
              "Exotic Contents / Pulse at the Centre of Being", 254)
    autumn = c("4jUPX-3My8U", ["Max Richter"], "Richter: Autumn 1 (2022)",
               "The New Four Seasons - Vivaldi Recomposed", 326)
    dubeau = c("h_C7rn3OV_U", ["Angèle Dubeau"], "Autumn Music 2 (From “Songs From Before”)",
               "Portrait: Max Richter", 221, "catalog")
    brk = c("zW-Xjh5_asY", ["Algal Bloom"], "III. Break", "Interval Music : 3 Short Forms for Piano", 215)
    gas = c("bWw6hMgRILQ", ["GAS"], "Pop 1", "Pop", 312, "catalog")
    piano4 = c("BAtsCOMOuI4", ["Rainfall Keys"], "Thunderstorm Piano IV", "Thunderstorm Piano", 189, "catalog")
    piano2 = c("6xbc4vvc9e0", ["Rainfall Keys"], "Thunderstorm Piano II", "Thunderstorm Piano", 212, "catalog")
    bliss = c("885Aucjd-FE", ["Tibetan Eclipse"], "Thunder Bliss",
              "Himalayan Thunderstorms and the Silent Wisdom of Wind Chimes", 272, "catalog")
    noise = c("zZQNeKqhHLQ", ["Tibetan Eclipse"], "Thunder Noise",
              "Storms of Enlightenment: Buddha’s Presence in Tibetan Thunder", 329, "catalog")
    deep = c("MtGd1AYagWE", ["Tibetan Eclipse"], "Deep Thunder",
             "Wind Chimes Sing to the Sky: Mystical Storms in Tibet", 190)
    penrose = c("rhXoLfASom0", ["Max Cooper"], "Penrose Tiling", "Yearning for the Infinite", 303)
    unspoken = c("UEAeOcRNJ4c", ["Max Cooper"], "Unspoken Words", "Unspoken Words", 250)
    penrose_rmx = c("4M0GWvbN8fk", ["Max Cooper"], "Penrose Tiling (Max Cooper Remix)",
                    "Yearning for the Infinite Remixed", 278)

    def status(self, query, cand):
        return match_track(query, cand)["status"]

    def test_feedback_queries_now_match(self):
        for query, cand in [
            ("Max Cooper - Pulse At The Centre Of Being", self.pulse),
            ("Max Richter - Richter: Autumn 1 (2022)", self.autumn),
            ("Max Richter - Autumn 1", self.autumn),
            ("Angèle Dubeau - Autumn Music 2", self.dubeau),
            ("Algal Bloom III. Break", self.brk),
            ("Algal Bloom - III. Break", self.brk),
            ("Algal Bloom Break Interval Music", self.brk),
            ("Gas - Pop 1", self.gas),
            ("GAS - Pop 1 (Remastered)", self.gas),
            ("Rainfall Keys - Thunderstorm Piano IV", self.piano4),
            ("Rainfall Keys - Thunderstorm Piano II", self.piano2),
            ("Tibetan Eclipse - Thunder Bliss", self.bliss),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.status(query, cand), "ok")
        self.assertEqual(self.status("Wolfgang Voigt Gas Pop 1", self.gas), "close")

    def test_neighbours_are_mismatches(self):
        self.assertEqual(self.status("Rainfall Keys - Thunderstorm Piano IV", self.piano2), "mismatch")
        self.assertEqual(self.status("Rainfall Keys - Thunderstorm Piano II", self.piano4), "mismatch")
        self.assertEqual(self.status("Tibetan Eclipse - Thunder Bliss", self.noise), "mismatch")
        self.assertEqual(self.status("Tibetan Eclipse Thunder Bliss", self.deep), "mismatch")

    def test_dashless_query_naming_two_titles_prefers_the_one_after_the_artist(self):
        # "Unspoken Words" is both the album words the session added and
        # another Max Cooper track; both explain the query equally well
        # except that Penrose Tiling directly follows the artist.
        cands = [self.unspoken, self.penrose_rmx, self.penrose]
        for order in (cands, cands[::-1]):
            ranked = rank_candidates("Max Cooper Penrose Tiling Unspoken Words", [dict(x) for x in order])
            self.assertEqual(ranked[0]["videoId"], "rhXoLfASom0")
            self.assertEqual(ranked[0]["match"]["status"], "close")
            self.assertIsNone(ambiguity_note(ranked))


if __name__ == "__main__":
    unittest.main()
