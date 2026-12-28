# Exclude-lists (`--exclude-dir`, opt-in)

By default `build_playlist.py` has no memory of past playlists — every `--plan`/`--sync` run is
independent, and nothing is checked against or added to any exclude-list. No-reuse tracking
(which playlists' and individual tracks' videoIds should never be added again) only activates
when an exclude-dir is available, and is per-consumer, not global: each skill built on this
engine (or an ad hoc request that wants it) picks its own dir, which holds two files:
`exclude-playlists.json` (`{"id", "name"}` entries, managed by
`--add-exclude`/`--remove-exclude`/`--finalize`) and `exclude-tracks.json` (`{"videoId", "name",
"duration_seconds"}` entries, managed by `--add-exclude-track`/`--list-exclude-tracks`). Candidate
pools, the opposite (playlists to draw *from*), sit beside them in `candidate-playlists.json`; see
`protocol-config.md`.
`ytm.get_used_tracks(client, exclude_dir)` unions both, fetching each excluded playlist's
current contents live.

**Matching is by recording, not just videoId.** The same recording often has several videoIds
(an album track and its single, a re-upload), so a plan track is also "already used" when
`ytm.track_key()` matches a used track and the lengths agree within 5 s. The key is the first
artist, the base title and its version tags, all lowercased with accents and punctuation
removed:
- Release labels are ignored: *Remastered [year]*, *Album Version*, *Original Mix*,
  *Official Audio/Video*.
- Any other qualifier is a different track: remix, rework, edit, extended, live, feat., 3D and
  so on. So "Origins (Extended)" is not "Origins".
- The same key at a different length gives an advisory "possible other version of a used
  track", not a block, since it may be a different cut.
- Entries without a stored length (older exclude-track entries) match any length.
- For banned tracks (`exclude-tracks.json`), *any* other version of the title (remix, edit,
  live, ...) gives an advisory "other version of a banned track". It may be substantially
  different, so listen, and ban it too with `--add-exclude-track` if it's no better.
- The dry-run names which used track and playlist matched. Two entries in one plan that are
  the same recording are flagged as `DUPLICATE`.
- A re-titled reissue still slips through: catching it would need audio fingerprinting. Without an exclude-dir, `--plan`/`--sync` skip this check
entirely (empty exclude set) and `--finalize`/`--add-exclude`/etc. are simply unavailable
(they error if invoked without one, since there'd be nowhere to write).

The exclude-dir comes from, in order: **`--exclude-dir DIR`** on the command line; a
**`--protocol`'s `"data_subdir"`** inside the private data repo (`data-repo.md`), when that repo
is found; or the **`--protocol`'s `"exclude_dir"`**, a per-machine path (see
`protocol-config.md`). Plan runs and `--list-exclude-tracks` print the path and which source it
came from. In a cloud session without the data repo, live writes that would use a protocol's
per-machine `exclude_dir` are refused (exit 2): they'd silently reuse tracks, or lose the edit
with the VM. Baking `exclude_dir` into a protocol lets a consuming skill (e.g.
ketamine-infusion-playlist) always get no-reuse tracking just by passing `--protocol`, without
repeating `--exclude-dir` on every invocation.
