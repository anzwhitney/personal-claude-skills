"""The Deezer-preview fallback for audio analysis, with no network: Deezer
search, downloads, yt-dlp and the analyzer are all faked
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import audio

LABEL = "Max Cooper - Penrose Tiling"
HIT = {"id": 42, "title": "Penrose Tiling", "duration": 301, "preview": "https://cdnt-preview.dzcdn.net/signed",
       "artist": {"name": "Max Cooper"}, "album": {"title": "Yearning for the Infinite"}}
FULL_FEATURES = {
    "voice_frac": 0.1, "voice_mean": 0.1, "voice_segments": [[10, 20]], "relaxed": 0.5, "arousal": 5.0,
    "valence": 5.0, "lufs": -14.0, "lra": 5.0, "loud_start": -20.0, "loud_end": -25.0, "loud_contour": [-14.0] * 10,
    "onset_rate": 2.0, "bpm": 120.0, "bpm_conf": 3.0, "key": "A", "scale": "minor", "key_strength": 0.7,
    "styles": [["Electronic/Ambient", 0.6]], "duration": 30,
}


def fake_urlopen(url, *args, **kwargs):
    fake_urlopen.urls.append(url)
    return io.BytesIO(b"mp3 bytes")


class FetchPreviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        fake_urlopen.urls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, hits, duration=300):
        with mock.patch.object(audio, "_deezer_search", return_value=hits) as search, \
             mock.patch.object(audio.urllib.request, "urlopen", fake_urlopen):
            try:
                return audio.fetch_preview(LABEL, duration, Path(self.tmp.name)), search
            except audio.NoPreviewError:
                return None, search

    def test_match_is_downloaded(self):
        path, search = self.fetch([HIT])
        self.assertEqual(path.read_bytes(), b"mp3 bytes")
        self.assertEqual(fake_urlopen.urls, [HIT["preview"]])
        self.assertIn('artist:"Max Cooper"', search.call_args_list[0].args[0])

    def test_duration_mismatch_gives_no_preview(self):
        path, search = self.fetch([HIT], duration=330)
        self.assertIsNone(path)
        self.assertEqual(fake_urlopen.urls, [])
        self.assertEqual(search.call_count, 2)  # fielded query, then the plain label

    def test_wrong_track_is_skipped(self):
        other = {**HIT, "title": "Order from Chaos", "id": 7}
        path, _ = self.fetch([other, HIT])
        self.assertTrue(path.name.endswith("42.mp3"))

    def test_needs_label_and_duration(self):
        for label, duration in ((None, 300), (LABEL, None)):
            with self.assertRaises(audio.NoPreviewError):
                audio.fetch_preview(label, duration, Path(self.tmp.name))


class FakeYtDlp(types.ModuleType):
    def __init__(self, message):
        super().__init__("yt_dlp")
        error = type("DownloadError", (Exception,), {})
        self.utils = types.SimpleNamespace(DownloadError=error)
        outer = self

        class YoutubeDL:
            def __init__(self, opts):
                outer.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download):
                outer.calls += 1
                raise error(message)

        self.YoutubeDL = YoutubeDL
        self.calls = 0


class FetchAudioTest(unittest.TestCase):
    def test_cloud_tries_yt_dlp(self):
        fake = FakeYtDlp("ERROR: [youtube] vid: Sign in to confirm you're not a bot")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}), \
             mock.patch.dict(sys.modules, {"yt_dlp": fake, "deno": None}):
            with self.assertRaises(audio.BotCheckError):
                audio.fetch_audio("vid", Path("/nonexistent"))
        self.assertEqual(fake.calls, 1)

    def test_honours_the_environments_cas(self):
        for env, expected in (({"SSL_CERT_FILE": "/proxy-ca.pem"}, {"no-certifi"}),
                              ({"SSL_CERT_FILE": "", "SSL_CERT_DIR": ""}, None)):
            fake = FakeYtDlp("Sign in to confirm")
            with mock.patch.dict(os.environ, env), \
                 mock.patch.dict(sys.modules, {"yt_dlp": fake, "deno": None}):
                with self.assertRaises(audio.BotCheckError):
                    audio.fetch_audio("vid", Path("/nonexistent"))
            self.assertEqual(fake.opts.get("compat_opts"), expected)

    def test_bot_check_is_not_retried(self):
        fake = FakeYtDlp("ERROR: [youtube] vid: Sign in to confirm you're not a bot")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": ""}), \
             mock.patch.dict(sys.modules, {"yt_dlp": fake, "deno": None}), \
             mock.patch.object(audio.time, "sleep") as sleep:
            with self.assertRaises(audio.BotCheckError):
                audio.fetch_audio("vid", Path("/nonexistent"))
        self.assertEqual(fake.calls, 1)
        sleep.assert_not_called()

    def test_other_errors_still_retry(self):
        fake = FakeYtDlp("HTTP Error 403: Forbidden")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": ""}), \
             mock.patch.dict(sys.modules, {"yt_dlp": fake, "deno": None}), \
             mock.patch.object(audio.time, "sleep"):
            with self.assertRaises(fake.utils.DownloadError):
                audio.fetch_audio("vid", Path("/nonexistent"))
        self.assertEqual(fake.calls, 3)


class AnalyzeFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stored = {}
        self.queued = []
        self.analyzer = object.__new__(audio.Analyzer)  # skip loading essentia models
        self.analyzer.analyze_file = lambda path: (dict(FULL_FEATURES), {"styles": [1.0]})
        patches = [
            mock.patch.object(audio, "AUDIO_TMP_DIR", Path(self.tmp.name)),
            mock.patch.object(audio, "_store", lambda vid, feats, vectors: self.stored.update({vid: feats})),
            mock.patch.object(audio, "cached_features", return_value=None),
            mock.patch.object(audio.audio_queue, "add", lambda vid, *rest: self.queued.append(vid)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def analyze(self, fetch_error=None, preview=True, env=None, refresh=False):
        def fetch_audio(video_id, dest):
            if fetch_error:
                raise fetch_error
            return dest / "full.m4a"

        def fetch_preview(label, duration, dest):
            if not preview:
                raise audio.NoPreviewError("no match")
            return dest / "preview.mp3"

        with mock.patch.object(audio, "fetch_audio", fetch_audio), \
             mock.patch.object(audio, "fetch_preview", fetch_preview), \
             mock.patch.dict(os.environ, env or {}), \
             contextlib.redirect_stderr(io.StringIO()) as self.stderr:
            return self.analyzer.analyze("vid", LABEL, duration_seconds=301, refresh=refresh)

    def test_full(self):
        feats = self.analyze()
        self.assertEqual(feats["source"], "full")
        self.assertIn("loud_start", feats)
        self.assertEqual(self.queued, [])

    def test_bot_check_falls_back_to_preview(self):
        feats = self.analyze(audio.BotCheckError("bot"))
        self.assertEqual(feats["source"], "preview")
        for key in audio.PREVIEW_OMITTED:
            self.assertNotIn(key, feats)
        self.assertEqual(feats["arousal"], 5.0)
        self.assertEqual(self.stored["vid"]["source"], "preview")
        self.assertEqual(feats["duration"], 301)  # the track's length, not the 30 s excerpt's
        self.assertIn("using a 30 s preview (bot)", self.stderr.getvalue())
        self.assertEqual(self.queued, ["vid"])

    def test_failed_refresh_keeps_full_features(self):
        full = {**FULL_FEATURES, "source": "full"}
        with mock.patch.object(audio, "cached_features", return_value=full):
            self.assertIs(self.analyze(audio.BotCheckError("bot"), refresh=True), full)
        self.assertEqual(self.stored, {})

    def test_failed_refresh_may_replace_a_preview(self):
        with mock.patch.object(audio, "cached_features", return_value={"source": "preview"}):
            self.assertEqual(self.analyze(audio.BotCheckError("bot"), refresh=True)["source"], "preview")
        self.assertIn("vid", self.stored)

    def test_any_fetch_failure_falls_back(self):
        self.assertEqual(self.analyze(RuntimeError("403"))["source"], "preview")

    def test_fallback_off(self):
        with self.assertRaises(audio.BotCheckError):
            self.analyze(audio.BotCheckError("bot"), env={"YTM_AUDIO_PREVIEW_FALLBACK": "0"})

    def test_no_preview_reports_both_reasons(self):
        with self.assertRaisesRegex(RuntimeError, "bot.*no match"):
            self.analyze(audio.BotCheckError("bot"), preview=False)
        self.assertEqual(self.stored, {})
        self.assertEqual(self.queued, ["vid"])

    def test_force_preview(self):
        self.assertEqual(self.analyze(env={"YTM_FORCE_PREVIEW": "1"})["source"], "preview")


class PreviewDisplayTest(unittest.TestCase):
    def test_transition_skips_edges_for_previews(self):
        full = {**FULL_FEATURES, "source": "full"}
        preview = {k: v for k, v in full.items() if k not in audio.PREVIEW_OMITTED}
        preview["source"] = "preview"
        t = audio.transition(full, preview)
        self.assertIsNone(t["loudness_rise_lu"])
        self.assertTrue(t["preview"])
        self.assertEqual(t["arousal_delta"], 0.0)
        t = audio.transition(preview, full)
        self.assertIsNone(t["loudness_rise_lu"])
        t = audio.transition(full, full)
        self.assertFalse(t["preview"])
        self.assertIsNotNone(t["loudness_rise_lu"])

    def test_summary_marks_previews(self):
        preview = {k: v for k, v in FULL_FEATURES.items() if k not in audio.PREVIEW_OMITTED}
        self.assertIn("(preview)", audio.summary_columns({**preview, "source": "preview"}))
        self.assertIn("?>?", audio.summary_columns({**preview, "source": "preview"}))
        self.assertNotIn("(preview)", audio.summary_columns({**FULL_FEATURES, "source": "full"}))


if __name__ == "__main__":
    unittest.main()
