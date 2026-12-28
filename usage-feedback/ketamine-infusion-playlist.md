# ketamine-infusion-playlist: usage feedback

Open feedback first. When a PR fixes an entry, it replaces the entry with a one-line pointer
under **Resolved**; the full text stays in git history. Feedback about the shared engine goes in
[yt-music-playlist.md](yt-music-playlist.md).

- **Adding a candidate pool isn't documented, and needs a skills-repo PR** (2026-12-28). Pools live in
  `protocol.json`, so a new one isn't seen by `--check-availability`, `--prune-unavailable` or
  `--queue --pools` until a branch is merged, while its analysis queue goes straight to the data
  repo. `curation-notes.md` lists the same pools again by hand. Consider keeping the pool list in
  the data repo, with an `--add-pool ID` command.

## Resolved

- Audio-model downloads failed TLS verification on a python.org Python (2026-12-03): #18
  (certifi's CA bundle).
- The venv's Python version (3.13 or older) wasn't stated where the venv is created
  (2026-12-03): #18.
- `curation-notes.md` said reference tracks were already cached, but the cache was per machine
  (2026-12-03): #19; the data repo (#28) now shares the cache.
- Field recordings' noisy arousal scores tripped the Build arc check (2026-12-03): #19
  (`arc_exclude_styles`).
