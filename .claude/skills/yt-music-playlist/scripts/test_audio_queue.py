"""The queue of tracks for full analysis at home
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import analyze_tracks
import audio
import audio_queue
import ytm

V1, V2 = "aaaaaaaaaa1", "aaaaaaaaaa2"
FULL = {"source": "full", "analyzer_version": audio.ANALYZER_VERSION}


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.features = {}
        env = {k: v for k, v in os.environ.items() if k != "YTM_AUDIO_QUEUE"}
        for p in (mock.patch.object(ytm, "DATA_ROOT", self.root),
                  mock.patch.object(audio, "load_features_cache", lambda: self.features),
                  mock.patch.dict(os.environ, env, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.new_process()

    def new_process(self):
        audio_queue._request.update(path=None, tracks=[])

    def files(self):
        return sorted((self.root / "yt-music-playlist" / "audio-queue" / "requests").glob("*.json"))

    def queued(self):
        return [t["videoId"] for _, tracks in audio_queue.load_requests() for t in tracks]

    def test_one_file_per_process(self):
        self.assertTrue(audio_queue.add(V1, "A - 1", 200))
        self.assertTrue(audio_queue.add(V2, "A - 2", 300))
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(json.loads(self.files()[0].read_text())["tracks"][1],
                         {"videoId": V2, "label": "A - 2", "duration": 300, "priority": "session"})
        self.new_process()
        audio_queue.add("aaaaaaaaaa3", "A - 3", 200)
        self.assertEqual(len(self.files()), 2)

    def test_not_queued_twice_unless_more_urgent(self):
        self.assertTrue(audio_queue.add(V1, "A - 1", 200, "ahead"))
        self.assertFalse(audio_queue.add(V1, "A - 1", 200, "ahead"))
        self.assertTrue(audio_queue.add(V1, "A - 1", 200, "session"))
        self.assertFalse(audio_queue.add(V1, "A - 1", 200, "ahead"))

    def test_done_tracks_are_not_queued(self):
        self.features[V1] = FULL
        self.assertFalse(audio_queue.add(V1, "A - 1", 200))
        failed = self.root / "yt-music-playlist" / "audio-queue" / "failed.json"
        failed.parent.mkdir(parents=True)
        failed.write_text(json.dumps({V2: {"attempts": audio_queue.MAX_ATTEMPTS}}))
        self.assertFalse(audio_queue.add(V2, "A - 2", 200))
        self.assertEqual(self.files(), [])

    def test_a_preview_is_not_done(self):
        self.features[V1] = {**FULL, "source": "preview"}
        self.assertTrue(audio_queue.add(V1, "A - 1", 200))

    def test_off_without_a_data_repo_or_by_env(self):
        with mock.patch.object(ytm, "DATA_ROOT", None):
            self.assertFalse(audio_queue.add(V1, "A - 1", 200))
        with mock.patch.dict(os.environ, {"YTM_AUDIO_QUEUE": "0"}):
            self.assertFalse(audio_queue.add(V1, "A - 1", 200))

    def test_malformed_requests_are_dropped(self):
        folder = self.root / "yt-music-playlist" / "audio-queue" / "requests"
        folder.mkdir(parents=True)
        (folder / "1.json").write_text("{oops")
        (folder / "2.json").write_text('{"tracks": [{"videoId": "../../etc/x"}, {"videoId": 7}, "x", {"videoId": "%s"}]}' % V1)
        (folder / "3.json").write_text("[]")
        self.assertEqual(self.queued(), [V1])

    def test_cmd_queue(self):
        self.features[V1] = FULL
        found = {"artist": "A", "title": "Two", "duration_seconds": 300}
        with mock.patch.object(analyze_tracks, "cached_features", self.features.get), \
             mock.patch.object(analyze_tracks, "lookup_video", lambda c, v: found if v == V2 else None), \
             contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            items = [{"videoId": v, "label": v} for v in (V1, V2, "aaaaaaaaaa3")]
            items.append({"videoId": "aaaaaaaaaa4", "label": "A - Wrong", "duration": 1, "mismatch": True})
            self.assertEqual(analyze_tracks.cmd_queue(None, items, "ahead"), 0)
        self.assertIn("queued A - Two", out.getvalue())
        self.assertIn("1 of 4", out.getvalue())
        self.assertIn("NOT FOUND: aaaaaaaaaa3", err.getvalue())
        self.assertEqual(audio_queue.load_requests()[0][1][0]["duration"], 300)

    def test_pools_needs_a_protocol(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            analyze_tracks.parse_args(["--queue", "--pools"])


if __name__ == "__main__":
    unittest.main()
