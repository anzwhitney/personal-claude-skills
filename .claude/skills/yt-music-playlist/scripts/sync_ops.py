"""Diff-based playlist sync: the fewest item edits that turn a live playlist
into a plan's track list.

Every Data API write costs 50 quota units, so --sync no longer empties and
refills the playlist (~1,500 units for 15 tracks). plan_sync_ops() keeps a
longest common subsequence of the current items in place, reuses a
misplaced copy of a wanted track by moving it, deletes the rest (including
surplus duplicates), and inserts what's missing at its target position.

An item is {"item_id", "videoId", ...} (item_id may be None in a dry-run,
which reads the playlist without credentials). An op is one of
  {"op": "delete", "item": item}
  {"op": "insert", "videoId": v, "position": i}
  {"op": "move", "item": item, "position": i}
with positions as the zero-based index the item has right after that op,
applied in list order (deletes come first).
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

_NEW = object()


def _lcs_pairs(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """Index pairs (i, j) of one longest common subsequence of a and b."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == b[j] else max(dp[i + 1][j], dp[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if a[i] == b[j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def plan_sync_ops(current: list[dict[str, Any]], target: list[str]) -> list[dict[str, Any]]:
    """Ops that turn `current` (items in playlist order) into `target`
    (videoIds in order)."""
    pairs = _lcs_pairs([c["videoId"] for c in current], target)
    kept = {ci for ci, _ in pairs}
    owner: list[Any] = [_NEW] * len(target)  # slot -> current index, or _NEW
    for ci, ti in pairs:
        owner[ti] = ci
    spare: dict[str, deque[int]] = defaultdict(deque)
    for ci, c in enumerate(current):
        if ci not in kept:
            spare[c["videoId"]].append(ci)
    for ti, vid in enumerate(target):
        if owner[ti] is _NEW and spare[vid]:
            owner[ti] = spare[vid].popleft()  # a misplaced copy: move it rather than delete + insert
    slot_of = {ci: ti for ti, ci in enumerate(owner) if ci is not _NEW}

    ops: list[dict[str, Any]] = [{"op": "delete", "item": current[ci]}
                                 for ci in range(len(current)) if ci not in slot_of]
    # Kept items never move. Fill every other slot in target order, placing
    # each item right after its target predecessor (already in place by
    # then), or first. An item stays right after its predecessor from then
    # on, so the result is the target, with one op per non-kept slot.
    state: list[Any] = [ci for ci in range(len(current)) if ci in slot_of]
    keys = [("new", ti) if ci is _NEW else ci for ti, ci in enumerate(owner)]
    for ti, key in enumerate(keys):
        if key in kept:
            continue
        position = state.index(keys[ti - 1]) + 1 if ti else 0
        if key in state:
            if state.index(key) == position:  # already right after its predecessor
                continue
            state.remove(key)
            position = state.index(keys[ti - 1]) + 1 if ti else 0
            state.insert(position, key)
            ops.append({"op": "move", "item": current[key], "position": position})
        else:
            state.insert(position, key)
            ops.append({"op": "insert", "videoId": target[ti], "position": position})
    return ops


def apply_to_list(video_ids: list[str], ops: list[dict[str, Any]], current: list[dict[str, Any]]) -> list[str]:
    """Simulate ops on a playlist given as videoIds (for tests and checks).
    `current` is the item list the ops were planned from."""
    state = list(range(len(current)))
    vids = {i: c["videoId"] for i, c in enumerate(current)}
    index = {id(c): i for i, c in enumerate(current)}
    for n, op in enumerate(ops):
        if op["op"] == "delete":
            state.remove(index[id(op["item"])])
        elif op["op"] == "insert":
            key = ("new", n)
            vids[key] = op["videoId"]
            state.insert(op["position"], key)
        else:
            key = index[id(op["item"])]
            state.remove(key)
            state.insert(op["position"], key)
    return [vids[k] for k in state]


def apply_ops(writer, playlist_id: str, ops: list[dict[str, Any]]) -> None:
    for op in ops:
        if op["op"] == "delete":
            writer.delete(op["item"])
        elif op["op"] == "insert":
            writer.insert(playlist_id, op["videoId"], op["position"])
        else:
            writer.move(op["item"], op["position"])


def describe(op: dict[str, Any], names: dict[str, str] | None = None) -> str:
    names = names or {}
    vid = op.get("videoId") or op["item"]["videoId"]
    label = f"{names[vid]} [{vid}]" if vid in names else vid
    if op["op"] == "delete":
        return f"remove  {label}"
    if op["op"] == "insert":
        return f"insert  {label} at {op['position'] + 1}"
    return f"move    {label} to {op['position'] + 1}"
