"""analyze_tracks.py --library: which analysed tracks are free to use
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import unittest
from unittest import mock

import analyze_tracks
import audio
from ytm import UsedTracks


def feats(label, arousal=4.0, duration=200, source="full", version=audio.ANALYZER_VERSION):
    return {"label": label, "arousal": arousal, "duration": duration, "source": source, "analyzer_version": version,
            "voice_frac": 0.0, "relaxed": 0.5, "lufs": -14.0, "bpm": 100.0, "bpm_conf": 2.0, "key": "A", "scale": "minor"}


class LibraryTest(unittest.TestCase):
    def library(self, features, used=None):
        with mock.patch.object(audio, "load_features_cache", return_value=features):
            return analyze_tracks.library_items(features, used or UsedTracks())

    def test_sorted_by_arousal(self):
        items = self.library({"b": feats("B - Loud", 6.0), "a": feats("A - Quiet", 3.0)})
        self.assertEqual([i["videoId"] for i in items], ["a", "b"])

    def test_leaves_out_previews_and_old_analyses(self):
        self.assertEqual(self.library({"p": feats("A - P", source="preview"), "o": feats("A - O", version=1)}), [])

    def test_leaves_out_used_tracks_and_their_other_uploads(self):
        used = UsedTracks()
        used.add("u", "A", "Used", 200, "Water")
        items = self.library({"u": feats("A - Used"), "u2": feats("A - Used", duration=202), "f": feats("A - Free")}, used)
        self.assertEqual([i["videoId"] for i in items], ["f"])

    def test_other_version_of_a_banned_title_is_noted(self):
        used = UsedTracks()
        used.add("x", "A", "Banned", 200, "track exclude-list", any_version=True)
        items = self.library({"r": feats("A - Banned (Remix)", duration=300)}, used)
        self.assertIn("another version of 'A - Banned'", items[0]["note"])

    def test_two_uploads_of_one_recording_appear_once(self):
        items = self.library({"a": feats("A - T"), "b": feats("A - T", duration=201), "c": feats("A - T", duration=400)})
        self.assertEqual(sorted(i["videoId"] for i in items), ["a", "c"])

    def test_unlabelled_tracks_get_names(self):
        track = {"artist": "A", "title": "Found"}
        with mock.patch.object(analyze_tracks, "lookup_video", side_effect=lambda c, v: track if v == "x" else None) as lookup, \
             mock.patch.object(analyze_tracks, "set_labels") as save, contextlib.redirect_stderr(io.StringIO()):
            named = analyze_tracks.name_unlabelled(None, {"x": feats("x"), "y": feats(None), "z": feats("A - Z")})
        self.assertEqual([f["label"] for f in named.values()], ["A - Found", "y", "A - Z"])
        self.assertEqual(lookup.call_count, 2)
        save.assert_called_once_with({"x": "A - Found"})

    def test_segment_counts(self):
        items = self.library({"a": feats("A - 1", 3.0), "b": feats("A - 2", 5.0)})
        lines = analyze_tracks.segment_counts(items, [{"name": "Build", "arousal_range": [3.0, 4.0]}, {"name": "Peak"}])
        self.assertEqual(lines, ["  Build: 1 within its usual arousal range (3.0-4.0)"])

    def test_library_takes_no_tracks(self):
        self.assertTrue(analyze_tracks.parse_args(["--library"]).library)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            analyze_tracks.parse_args(["--library", "A - T"])


if __name__ == "__main__":
    unittest.main()
