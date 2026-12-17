"""Tests for analyze_tracks' command line (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import unittest

import analyze_tracks


class ParseArgsTest(unittest.TestCase):
    def test_dash_led_video_id_is_a_track(self):
        args = analyze_tracks.parse_args(["-X4JPBx0Ez0", "Artist - T"])
        self.assertEqual(args.tracks, ["-X4JPBx0Ez0", "Artist - T"])

    def test_dash_led_video_id_as_option_value(self):
        args = analyze_tracks.parse_args(["--similar-to", "-9Fa_E9T8nk", "9GAEx0WpkG8"])
        self.assertEqual(args.similar_to, "-9Fa_E9T8nk")
        self.assertEqual(args.tracks, ["9GAEx0WpkG8"])

    def test_double_dash_still_works(self):
        args = analyze_tracks.parse_args(["--json", "--", "-9Fa_E9T8nk"])
        self.assertEqual(args.tracks, ["-9Fa_E9T8nk"])
        self.assertTrue(args.json)

    def test_unknown_option_still_errors(self):
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            analyze_tracks.parse_args(["--bogus", "Artist - T"])
        self.assertEqual(cm.exception.code, 2)

    def test_needs_some_tracks(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            analyze_tracks.parse_args([])


if __name__ == "__main__":
    unittest.main()
