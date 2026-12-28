"""home/worker.py against a throwaway data repo, with a fake analyser
(run: python3 -m unittest discover scripts)."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import audio
import audio_queue

HOME = Path(__file__).resolve().parent / "home"
spec = importlib.util.spec_from_file_location("home_worker", HOME / "worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

IDS = [f"aaaaaaaaa{n:02d}" for n in range(60)]
FULL = {"source": "full", "analyzer_version": audio.ANALYZER_VERSION}


@unittest.skipUnless(shutil.which("git"), "git not installed")
class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = {"HOME": str(self.base), "GIT_CONFIG_NOSYSTEM": "1"}
        for p in (mock.patch.dict(os.environ, env),
                  mock.patch.object(audio, "encode_vectors", lambda v: v)):  # no numpy needed
            p.start()
            self.addCleanup(p.stop)
        self.remote, self.user = self.base / "remote.git", self.base / "user"
        self.run_git(self.base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.run_git(self.base, "clone", "-q", str(self.remote), str(self.user))
        (self.user / ".ytm-data-root").write_text("")
        self.user_push()
        self.now = 1_800_000_000
        self.analysed, self.sleeps = [], []

    def run_git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True).stdout

    def user_push(self, message="user"):
        self.run_git(self.user, "add", "-A")
        self.run_git(self.user, "commit", "-qm", message)
        self.run_git(self.user, "push", "-q", "origin", "HEAD:main")

    def user_pull(self):
        self.run_git(self.user, "pull", "-q", "--rebase", "origin", "main")

    def request(self, name, ids, priority="session", **extra):
        path = self.user / "yt-music-playlist" / "audio-queue" / "requests" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "tracks": [
            {"videoId": v, "label": f"A - {v}", "duration": 200, "priority": priority, **extra} for v in ids]}))
        return path

    def analyze(self, track):
        self.analysed.append(track["videoId"])
        return {**FULL, "label": track["label"]}, {"styles": "x"}

    def worker(self, analyze=None, powered=lambda: True):
        return worker.Worker(worker.Repo(self.base / "work" / "data", str(self.remote)), self.base / "work" / "state.json",
                             analyze=analyze or self.analyze, clock=lambda: self.now, sleep=self.sleeps.append,
                             powered=powered)

    def run_worker(self, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as self.out:
            return self.worker(*args, **kwargs).run()

    def remote_json(self, name):
        try:
            return json.loads(self.run_git(self.remote, "show", f"main:yt-music-playlist/{name}"))
        except subprocess.CalledProcessError:
            return None

    def commits(self):
        return self.run_git(self.remote, "log", "--format=%s", "main").splitlines()

    def test_analyses_and_clears_the_request(self):
        path = self.request("1", IDS[:2])
        self.user_push()
        self.assertEqual(self.run_worker(), 2)
        self.assertEqual(sorted(self.remote_json("audio-features.json")), IDS[:2])
        self.assertEqual(sorted(self.remote_json("audio-embeddings.json")), IDS[:2])
        self.user_pull()
        self.assertFalse(path.exists())

    def test_nothing_to_do_makes_no_commit(self):
        before = self.commits()
        self.assertEqual(self.run_worker(), 0)
        self.assertEqual(self.run_worker(), 0)
        self.assertEqual(self.commits(), before)

    def test_session_tracks_then_previews_then_ahead(self):
        self.request("1", [IDS[0]], "ahead")
        self.request("2", [IDS[1]])
        (self.user / "yt-music-playlist" / "audio-features.json").write_text(
            json.dumps({IDS[2]: {**FULL, "source": "preview", "label": "A - P"}, IDS[3]: {**FULL, "label": "A - F"}}))
        self.user_push()
        self.run_worker()
        self.assertEqual(self.analysed, [IDS[1], IDS[2], IDS[0]])

    def test_push_race_keeps_both_sides(self):
        self.request("1", IDS[:1])
        self.user_push()
        w = self.worker()
        push = w.repo.commit_and_push
        raced = []

        def racing_push(message):
            if not raced:
                raced.append(True)
                (self.user / "other.json").write_text("{}")
                self.user_push("raced")
            push(message)

        w.repo.commit_and_push = racing_push
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(w.run(), 1)
        self.assertIn("raced", self.commits())
        self.assertIn(IDS[0], self.remote_json("audio-features.json"))

    def test_failures_back_off_then_give_up(self):
        def fail(track):
            self.analysed.append(track["videoId"])
            raise RuntimeError("boom")

        path = self.request("1", IDS[:1])
        self.user_push()
        for attempt in range(1, audio_queue.MAX_ATTEMPTS + 1):
            self.run_worker(fail)
            self.run_worker(fail)  # too soon: not tried
            self.assertEqual(len(self.analysed), attempt)
            self.assertEqual(self.remote_json("audio-queue/failed.json")[IDS[0]]["attempts"], attempt)
            self.now += worker.RETRY_SECONDS
        self.run_worker(fail)
        self.assertEqual(len(self.analysed), audio_queue.MAX_ATTEMPTS)
        self.user_pull()
        self.assertFalse(path.exists())

    def test_success_clears_an_earlier_failure(self):
        def fail(track):
            raise RuntimeError("boom")

        self.request("1", IDS[:1])
        self.user_push()
        self.run_worker(fail)
        self.now += worker.RETRY_SECONDS
        self.run_worker()
        self.assertEqual(self.remote_json("audio-queue/failed.json"), {})

    def test_bot_check_pauses_without_counting_a_failure(self):
        def blocked(track):
            self.analysed.append(track["videoId"])
            raise audio.BotCheckError("Sign in to confirm")

        self.request("1", IDS[:3])
        self.user_push()
        self.run_worker(blocked)
        self.run_worker(blocked)
        self.assertEqual(len(self.analysed), 1)
        self.assertIsNone(self.remote_json("audio-queue/failed.json"))
        self.now += worker.RETRY_SECONDS
        self.assertEqual(self.run_worker(), 3)

    def test_long_tracks_are_never_downloaded(self):
        self.request("1", IDS[:1], duration=3600)
        self.user_push()
        self.run_worker()
        self.assertEqual(self.analysed, [])
        self.assertEqual(self.remote_json("audio-queue/failed.json")[IDS[0]]["attempts"], audio_queue.MAX_ATTEMPTS)

    def test_limits(self):
        self.request("1", IDS)
        self.user_push()
        with mock.patch.object(worker, "MAX_PER_RUN", 4), mock.patch.object(worker, "MAX_PER_DAY", 6):
            self.assertEqual([self.run_worker() for _ in range(3)], [4, 2, 0])
            self.now += 24 * 3600
            self.assertEqual(self.run_worker(), 4)

    def test_stops_when_unplugged_and_keeps_results(self):
        self.request("1", IDS[:3])
        self.user_push()
        self.assertEqual(self.run_worker(powered=lambda: False), 1)  # main() checks before the first track
        self.assertEqual(list(self.remote_json("audio-features.json")), [IDS[0]])

    def test_pushes_the_first_result_at_once_then_in_batches(self):
        self.request("1", IDS[:7])
        self.user_push()
        self.run_worker()
        self.assertEqual(self.commits()[:3], ["Home analysis: 1 track(s)", "Home analysis: 5 track(s)",
                                              "Home analysis: 1 track(s)"])
        body = self.run_git(self.remote, "log", "-1", "--skip=1", "--format=%b", "main")
        self.assertEqual(body.strip().splitlines(),
                         ["Analysed:"] + [f"- A - {v} ({v})" for v in IDS[1:6]])

    def test_commit_message(self):
        self.assertEqual(worker.commit_message({IDS[0]: ({}, {})}), f"Home analysis: 1 track(s)\n\nAnalysed:\n- {IDS[0]}")
        self.assertEqual(worker.commit_message({}), "Home analysis: record failed tracks")

    def test_refuses_a_repo_that_isnt_the_data_repo(self):
        (self.user / ".ytm-data-root").unlink()
        self.request("1", IDS[:1])
        self.user_push()
        w = self.worker()
        w.repo.ensure_clone()
        with self.assertRaisesRegex(worker.GitError, "not the data repo"):
            w.repo.reset_to_remote()


class PowerTest(unittest.TestCase):
    def check(self, out):
        with mock.patch.object(worker.subprocess, "run", return_value=mock.Mock(stdout=out)):
            return worker.on_ac_power()

    def test_power_source(self):
        self.assertTrue(self.check("Now drawing from 'AC Power'\n"))
        self.assertFalse(self.check("Now drawing from 'Battery Power'\n"))
        with mock.patch.object(worker.subprocess, "run", side_effect=FileNotFoundError):
            self.assertTrue(worker.on_ac_power())

    def test_battery_run_does_nothing(self):
        with mock.patch.object(worker, "on_ac_power", return_value=False), mock.patch.object(worker, "Worker") as made:
            self.assertEqual(worker.main([]), 0)
        made.assert_not_called()


class InstallerTest(unittest.TestCase):
    def test_bash_n(self):
        subprocess.run(["bash", "-n", str(HOME / "install_worker.sh")], check=True)


if __name__ == "__main__":
    unittest.main()
