# ketamine-infusion-playlist: usage feedback

Open feedback first. When a PR fixes an entry, it replaces the entry with a one-line pointer
under **Resolved**; the full text stays in git history. Feedback about the shared engine goes in
[yt-music-playlist.md](yt-music-playlist.md).

No open feedback.

## Resolved

- Audio-model downloads failed TLS verification on a python.org Python (2026-12-03): #18
  (certifi's CA bundle).
- The venv's Python version (3.13 or older) wasn't stated where the venv is created
  (2026-12-03): #18.
- `curation-notes.md` said reference tracks were already cached, but the cache was per machine
  (2026-12-03): #19; the data repo (#28) now shares the cache.
- Field recordings' noisy arousal scores tripped the Build arc check (2026-12-03): #19
  (`arc_exclude_styles`).
- Adding a candidate pool was undocumented and needed a skills-repo PR (2026-12-28): #45, #46
  (`--add-pool`; pools live in the data repo).
