#!/usr/bin/env python3
"""Git merge driver for the data repo's videoId-keyed JSON files.

Two machines that each add tracks to a cache touch neighbouring lines, which
git's line merge calls a conflict. This merges by key instead: a key changed
on one side takes that side's value. datarepo.sh registers it in the clone's
own git config, so nothing about it is committed to the data repo.

When both sides changed a key differently:
  --on-conflict ours   keep the upstream value (caches: either is fine, and
                       the features and embeddings files then agree)
  --on-conflict fail   exit 1, a normal git conflict (the user's verdicts)

Git calls it with %O %A %B (base, ours, theirs) and reads the result from %A.
During a rebase or a stash pop, "ours" is the upstream side.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_MISSING = object()


def dump_per_line(data: dict[str, Any]) -> str:
    """Diff-friendly JSON: sorted keys, one per line."""
    lines = [f"{json.dumps(k)}: {json.dumps(data[k], sort_keys=True, ensure_ascii=False)}" for k in sorted(data)]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def dump_indented(data: dict[str, Any]) -> str:
    """The lyrics cache's format."""
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def merge(base: dict, ours: dict, theirs: dict) -> tuple[dict, list[str]]:
    """(merged, keys both sides changed differently; those keep ours)."""
    merged, conflicts = {}, []
    for key in {**ours, **theirs}:
        b, o, t = (d.get(key, _MISSING) for d in (base, ours, theirs))
        if o != t and o != b and t != b:
            conflicts.append(key)
        value = t if o == b else o
        if value is not _MISSING:
            merged[key] = value
    return merged, conflicts


def _load(path: str) -> dict:
    text = Path(path).read_text()
    data = json.loads(text) if text.strip() else {}  # no common ancestor: an empty base
    if not isinstance(data, dict):
        raise ValueError(f"{path} isn't a JSON object")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--on-conflict", choices=("ours", "fail"), required=True)
    parser.add_argument("--indented", action="store_true", help="write indented JSON instead of one key per line")
    parser.add_argument("base")
    parser.add_argument("ours")
    parser.add_argument("theirs")
    args = parser.parse_args(argv)
    try:
        merged, conflicts = merge(_load(args.base), _load(args.ours), _load(args.theirs))
    except ValueError as exc:
        print(f"merge_keyed: {exc}", file=sys.stderr)
        return 1
    if conflicts and args.on_conflict == "fail":
        print(f"merge_keyed: both sides changed {', '.join(sorted(conflicts))}", file=sys.stderr)
        return 1
    Path(args.ours).write_text((dump_indented if args.indented else dump_per_line)(merged))
    return 0


if __name__ == "__main__":
    sys.exit(main())
