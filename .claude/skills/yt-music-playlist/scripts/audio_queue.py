"""Tracks waiting for a full analysis on a home machine.

YouTube blocks full downloads from cloud sessions. Tracks that could only be
previewed (or not analysed at all) are recorded here, in the private data
repo, for a machine where downloads work. Layout, under
<data root>/yt-music-playlist/audio-queue/:

  requests/<UTC time>-<random>.json   one file per process, so two sessions
                                      never edit the same file
  failed.json                         videoId -> {"error", "attempts",
                                      "last_attempt", "label"}; written only
                                      by the home machine

A request file holds {"version": 1, "tracks": [{"videoId", "label",
"duration", "priority"}]}. A track stays pending until the features cache
has a full analysis of it, or it has failed MAX_ATTEMPTS times.

Without a data repo there's nowhere shared to queue, so nothing happens.
YTM_AUDIO_QUEUE=0 turns queueing off.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

import ytm

PRIORITIES = ("session", "ahead")  # wanted for a current playlist / for later
MAX_ATTEMPTS = 3

_request: dict[str, Any] = {"path": None, "tracks": []}  # this process's file


def queue_dir(data_root: Path | None = None) -> Path | None:
    root = data_root or ytm.data_root()
    return root / ytm.DATA_SUBDIR / "audio-queue" if root else None


def enabled() -> bool:
    return os.environ.get("YTM_AUDIO_QUEUE") != "0" and queue_dir() is not None


def load_requests(data_root: Path | None = None) -> list[tuple[Path, list[dict[str, Any]]]]:
    """Every request file with its valid tracks. The worker acts on these
    unattended, so anything malformed is dropped."""
    folder = queue_dir(data_root)
    out = []
    for path in sorted((folder / "requests").glob("*.json")) if folder else []:
        try:
            tracks = json.loads(path.read_text())["tracks"]
            tracks = [t for t in tracks if isinstance(t, dict) and isinstance(t.get("videoId"), str)
                      and ytm.VIDEO_ID_RE.fullmatch(t["videoId"])]
        except (ValueError, KeyError, TypeError):
            tracks = []
        out.append((path, tracks))
    return out


def load_failed(data_root: Path | None = None) -> dict[str, dict[str, Any]]:
    folder = queue_dir(data_root)
    path = folder / "failed.json" if folder else None
    return json.loads(path.read_text()) if path and path.exists() else {}


def is_done(video_id: str, features: dict[str, Any], failed: dict[str, Any]) -> bool:
    """Nothing left to do: fully analysed, or given up on."""
    from audio import ANALYZER_VERSION, is_preview

    feats = features.get(video_id)
    if feats and not is_preview(feats) and feats.get("analyzer_version") == ANALYZER_VERSION:
        return True
    return (failed.get(video_id) or {}).get("attempts", 0) >= MAX_ATTEMPTS


def add(video_id: str, label: str | None, duration: int | None, priority: str = "session") -> bool:
    """Queue a track. False if queueing is off, or it's already queued at
    this priority or higher, fully analysed, or given up on."""
    from audio import load_features_cache

    if not enabled():
        return False
    rank = PRIORITIES.index(priority)
    for _, tracks in load_requests():
        if any(t["videoId"] == video_id and t.get("priority", "session") in PRIORITIES[:rank + 1] for t in tracks):
            return False
    if is_done(video_id, load_features_cache(), load_failed()):
        return False
    if _request["path"] is None:
        name = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}.json"
        _request["path"] = queue_dir() / "requests" / name
    _request["tracks"].append({"videoId": video_id, "label": label, "duration": duration, "priority": priority})
    path = _request["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "tracks": _request["tracks"]}, indent=2, ensure_ascii=False) + "\n")
    return True


def added_count() -> int:
    """Tracks this process has queued."""
    return len(_request["tracks"])
