#!/usr/bin/env python3
"""Analyse queued tracks on a home machine, where YouTube downloads work.

One run: if the machine is on AC power, fetch the private data repo, fully
analyse the tracks waiting in it (audio_queue.py) and the ones cached only as
previews, and push the features back. install_worker.sh runs this every
minute; with nothing to do, a run costs one `git ls-remote`.

It works in its own clone (STATE_DIR/worker/data), never in the user's
checkout, and only ever changes the two audio caches and failed.json. Before
each push it resets that clone to the remote and re-applies its results, so it
never merges and never force-pushes.

Limits: MAX_PER_RUN tracks a run, MAX_PER_DAY a day, PAUSE_SECONDS between
downloads, nothing over MAX_TRACK_SECONDS. A track that fails is tried again
after RETRY_SECONDS, up to audio_queue.MAX_ATTEMPTS times. If YouTube asks for
a sign-in here too, the worker stops for RETRY_SECONDS and counts no failure.

Usage:
    python3 worker.py                  one run (what launchd calls)
    python3 worker.py --any-power      also on battery
    python3 worker.py --status         what's waiting, done today, given up on
    python3 worker.py --retry-failed   forget past failures, then run
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import audio  # noqa: E402
import audio_queue  # noqa: E402
import ytm  # noqa: E402
from merge_keyed import dump_per_line  # noqa: E402

WORK_DIR = ytm.STATE_DIR / "worker"
MAX_PER_RUN = 40
MAX_PER_DAY = 200
PUSH_EVERY = 5
PAUSE_SECONDS = 5
RETRY_SECONDS = 6 * 3600
MAX_TRACK_SECONDS = 30 * 60
PUSH_ATTEMPTS = 3
GIT_TIMEOUT_SECONDS = 120


def log(message: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}", flush=True)


def on_ac_power() -> bool:
    """True on AC, or on a machine without pmset (not a Mac)."""
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10).stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return True
    return "'AC Power'" in out


class GitError(RuntimeError):
    pass


class Repo:
    """The worker's own clone of the data repo."""

    def __init__(self, path: Path, url: str | None) -> None:
        self.path, self.url = path, url

    def git(self, *args: str, cwd: Path | None = None) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=15")
        try:
            result = subprocess.run(["git", "-C", str(cwd or self.path), *args], capture_output=True, text=True,
                                    env=env, timeout=GIT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise GitError(f"git {args[0]} timed out") from None
        if result.returncode:
            lines = result.stderr.strip().splitlines()
            raise GitError(f"git {args[0]} failed: {lines[-1] if lines else result.returncode}")
        return result.stdout.strip()

    def ensure_clone(self) -> None:
        if (self.path / ".git").is_dir():
            return
        if not self.url:
            raise GitError("no data repo to clone; run install_worker.sh")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.git("clone", "--quiet", self.url, str(self.path), cwd=self.path.parent)

    def remote_head(self) -> str:
        return self.git("ls-remote", "origin", "HEAD").split()[0]

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def reset_to_remote(self) -> None:
        self.git("fetch", "--quiet", "origin")
        self.git("reset", "--quiet", "--hard", "origin/HEAD")
        if not (self.path / ytm.DATA_ROOT_MARKER).is_file():
            raise GitError(f"the clone has no {ytm.DATA_ROOT_MARKER}: not the data repo")

    def commit_and_push(self, message: str) -> None:
        self.git("add", "--all", ytm.DATA_SUBDIR)
        if not self.git("status", "--porcelain"):
            return
        self.git("-c", "user.name=playlist home worker", "-c", "user.email=playlist-worker@localhost",
                 "commit", "--quiet", "-m", message)
        branch = self.git("rev-parse", "--abbrev-ref", "origin/HEAD").removeprefix("origin/")
        self.git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")


def data_repo_url() -> str | None:
    root = ytm.data_root()
    if root is None:
        return None
    result = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True)
    return result.stdout.strip() or None


def commit_message(results: dict[str, tuple[dict, dict]]) -> str:
    """Names the tracks this commit adds to the cache, so `git log` shows when
    each one arrived. Failures are left out: failed.json records them."""
    if not results:
        return "Home analysis: record failed tracks"
    names = (f"- {feats['label']} ({v})" if feats.get("label") else f"- {v}" for v, (feats, _) in results.items())
    return f"Home analysis: {len(results)} track(s)\n\nAnalysed:\n" + "\n".join(names)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Worker:
    def __init__(self, repo: Repo, state_file: Path, analyze=None, clock=time.time, sleep=time.sleep,
                 powered=on_ac_power) -> None:
        self.repo, self.state_file = repo, state_file
        self.analyze = analyze or self._analyze
        self.clock, self.sleep, self.powered = clock, sleep, powered
        self.state = load_json(state_file)
        self._analyzer = None

    # --- state: {"day", "done_today", "paused_until"} ---

    def save_state(self) -> None:
        write_text(self.state_file, json.dumps(self.state) + "\n")

    def left_today(self) -> int:
        day = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if self.state.get("day") != day:
            self.state.update(day=day, done_today=0)
        return MAX_PER_DAY - self.state["done_today"]

    # --- what to do ---

    def features_file(self) -> Path:
        return self.repo.path / ytm.DATA_SUBDIR / audio.FEATURES_CACHE_FILE.name

    def embeddings_file(self) -> Path:
        return self.repo.path / ytm.DATA_SUBDIR / audio.EMBEDDINGS_CACHE_FILE.name

    def failed_file(self) -> Path:
        return audio_queue.queue_dir(self.repo.path) / "failed.json"

    def waiting(self) -> list[dict[str, Any]]:
        """Every track not done yet: queued for a session first, then cached
        previews, then those queued ahead."""
        features, failed = load_json(self.features_file()), load_json(self.failed_file())
        queued = [t for _, tracks in audio_queue.load_requests(self.repo.path) for t in tracks]
        previews = [{"videoId": v, "label": f.get("label"), "duration": f.get("duration")}
                    for v, f in features.items() if audio.is_preview(f) and ytm.VIDEO_ID_RE.fullmatch(v)]
        ordered = ([t for t in queued if t.get("priority") != "ahead"] + previews
                   + [t for t in queued if t.get("priority") == "ahead"])
        unique: dict[str, dict[str, Any]] = {}
        for track in ordered:
            if not audio_queue.is_done(track["videoId"], features, failed):
                unique.setdefault(track["videoId"], track)
        return list(unique.values())

    def due(self) -> list[dict[str, Any]]:
        """waiting(), minus tracks that failed recently."""
        failed = load_json(self.failed_file())
        return [t for t in self.waiting()
                if self.clock() - (failed.get(t["videoId"]) or {}).get("last_attempt", 0) >= RETRY_SECONDS]

    # --- doing it ---

    def _analyze(self, track: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        if self._analyzer is None:
            self._analyzer = audio.Analyzer()
        return self._analyzer.analyze_full(track["videoId"], track.get("label"))

    def publish(self, results: dict[str, tuple[dict, dict]], failures: dict[str, dict]) -> None:
        """Apply results onto the remote's current state and push."""
        for attempt in range(1, PUSH_ATTEMPTS + 1):
            self.repo.reset_to_remote()
            if results:
                features, embeddings = load_json(self.features_file()), load_json(self.embeddings_file())
                for video_id, (feats, vectors) in results.items():
                    features[video_id] = feats
                    embeddings[video_id] = audio.encode_vectors(vectors)
                write_text(self.features_file(), dump_per_line(features))
                write_text(self.embeddings_file(), dump_per_line(embeddings))
            failed = load_json(self.failed_file())
            updated = {v: f for v, f in {**failed, **failures}.items() if v not in results}
            if updated != failed:
                write_text(self.failed_file(), dump_per_line(updated))
            self.clear_finished_requests()
            try:
                self.repo.commit_and_push(commit_message(results))
                return
            except GitError:
                if attempt == PUSH_ATTEMPTS:
                    raise
                self.sleep(2 * attempt)

    def clear_finished_requests(self) -> None:
        features, failed = load_json(self.features_file()), load_json(self.failed_file())
        for path, tracks in audio_queue.load_requests(self.repo.path):
            if all(audio_queue.is_done(t["videoId"], features, failed) for t in tracks):
                path.unlink()

    def failure(self, track: dict[str, Any], error: str, final: bool = False) -> dict[str, Any]:
        before = load_json(self.failed_file()).get(track["videoId"]) or {}
        return {"label": track.get("label"), "error": error[:200], "last_attempt": int(self.clock()),
                "attempts": audio_queue.MAX_ATTEMPTS if final else before.get("attempts", 0) + 1}

    def run(self) -> int:
        """Returns how many tracks were analysed."""
        if self.clock() < self.state.get("paused_until", 0) or self.left_today() <= 0:
            return 0
        self.repo.ensure_clone()
        if self.repo.remote_head() != self.repo.head():
            self.repo.reset_to_remote()
        batch = self.due()[:min(MAX_PER_RUN, self.left_today())]
        if not batch:
            return 0
        log(f"{len(batch)} track(s) to analyse")
        results: dict[str, tuple[dict, dict]] = {}
        failures: dict[str, dict] = {}
        done = 0
        try:
            for i, track in enumerate(batch):
                if i and not self.powered():
                    log("on battery: stopping")
                    break
                name = f"{track.get('label')} ({track['videoId']})"
                duration = track.get("duration")
                if isinstance(duration, (int, float)) and duration > MAX_TRACK_SECONDS:
                    failures[track["videoId"]] = self.failure(track, "longer than 30 minutes", final=True)
                    log(f"skipped {name}: longer than 30 minutes")
                    continue
                if i:
                    self.sleep(PAUSE_SECONDS)
                self.state["done_today"] += 1
                self.save_state()
                try:
                    results[track["videoId"]] = self.analyze(track)
                    done += 1
                    log(f"analysed {name}")
                except audio.BotCheckError as exc:
                    self.state["paused_until"] = self.clock() + RETRY_SECONDS
                    self.save_state()
                    log(f"YouTube wants a sign-in here too; pausing for {RETRY_SECONDS // 3600} h ({exc})")
                    break
                except Exception as exc:  # noqa: BLE001 - recorded per track
                    error = f"{type(exc).__name__}: {(str(exc).splitlines() or [''])[0]}"
                    failures[track["videoId"]] = self.failure(track, error)
                    log(f"FAILED {name}: {error[:200]}")
                # The first result goes out at once: a session may be waiting.
                if results and (done == 1 or len(results) >= PUSH_EVERY):
                    self.publish(results, failures)
                    results, failures = {}, {}
        finally:
            if results or failures:
                self.publish(results, failures)
        return done


def print_status(worker: Worker) -> None:
    waiting, due = worker.waiting(), worker.due()
    failed = load_json(worker.failed_file())
    print(f"waiting: {len(waiting)} track(s), {len(due)} ready to try now")
    print(f"tried today: {MAX_PER_DAY - worker.left_today()} of at most {MAX_PER_DAY}")
    paused = worker.state.get("paused_until", 0) - time.time()
    if paused > 0:
        print(f"paused for another {paused / 3600:.1f} h (YouTube asked for a sign-in)")
    for video_id, f in failed.items():
        state = "given up" if f.get("attempts", 0) >= audio_queue.MAX_ATTEMPTS else "will retry"
        print(f"failed ({state}): {f.get('label')} ({video_id}): {f.get('error')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--any-power", action="store_true", help="also run on battery")
    parser.add_argument("--status", action="store_true", help="show what's waiting and what failed, then exit")
    parser.add_argument("--retry-failed", action="store_true", help="forget past failures and any pause first")
    args = parser.parse_args(argv)

    powered = (lambda: True) if args.any_power else on_ac_power
    if not args.status and not powered():
        return 0
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with (WORK_DIR / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.status or args.retry_failed:
                print("the worker is running now; see its log")
            return 0
        worker = Worker(Repo(WORK_DIR / "data", data_repo_url()), WORK_DIR / "state.json", powered=powered)
        awake = None
        try:
            if args.status or args.retry_failed:
                worker.repo.ensure_clone()
                worker.repo.reset_to_remote()
            if args.status:
                print_status(worker)
                return 0
            if args.retry_failed:
                worker.state.pop("paused_until", None)
                worker.save_state()
                if worker.failed_file().exists():
                    worker.failed_file().unlink()
                    worker.repo.commit_and_push("Home analysis: retry failed tracks")
            if sys.platform == "darwin":  # don't idle-sleep partway through a batch
                awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            worker.run()
        except GitError as exc:  # offline, or a push race: the next run retries
            log(str(exc))
            return 1
        finally:
            if awake:
                awake.terminate()
                awake.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
