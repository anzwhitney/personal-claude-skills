# ketamine-infusion-playlist: usage feedback

From a first run on a fresh machine (2026-12-03) that built "Ketamine — Autumn Forest". Most
items are about the shared `yt-music-playlist` engine the skill drives.

## Setup

- **Audio-model downloads fail TLS verification on a python.org Python.** `uv venv --python
  3.13` picked the python.org framework build, which has no CA bundle until its "Install
  Certificates" command runs. `audio.py`'s `urllib.request.urlopen` then fails every model
  download with `CERTIFICATE_VERIFY_FAILED`, so every track comes back unanalyzed. The
  workaround was `export SSL_CERT_FILE=$(venv python -c 'import certifi; print(certifi.where())')`
  before each command (certifi is already in the venv as a ytmusicapi dependency). Fix by
  having `audio.py` build its download context from certifi, or document the variable in
  `audio-analysis.md`.
- **The Python version the venv needs isn't stated where the venv is created.** Homebrew now
  ships Python 3.14, but `essentia-tensorflow`'s pin only has wheels up to 3.13 (noted in
  `audio-analysis.md`). `ytmusicapi-guide.md`'s install step still says Homebrew Python 3.11
  and uses plain `python3 -m venv`, which builds a 3.14 venv the audio install fails on.
  State the 3.13 requirement in the install step (e.g. `uv venv --python 3.13`).
- **`curation-notes.md` says the reference sessions' tracks "are already in the audio
  cache".** The cache is per machine, so on a new machine nothing is cached and every
  reference or pool lookup costs ~15-30s per track.

## Plans resolve every entry by search, and the top hit is often wrong

- **A bare videoId in a plan is treated as a search query.** `analyze_tracks.py` accepts
  videoIds, so it's natural to copy them into the plan. In `build_playlist.py` the id
  `ZGnWdL09Buk` (a forest field recording) resolved to an unrelated K-pop track with vocals.
  The dry-run's vocal check caught it, but only by luck of that track having lyrics. Accept
  videoIds in plans the way `analyze_tracks.py` does, or reject them.
- **"Artist - Title" queries copied exactly from search results still resolve to other
  tracks.** Seen in one session:
  - `Max Cooper - Pulse At The Centre Of Being` → "Repetition (feat. James Yorkston)" (vocals);
    the bare title `Pulse At The Centre Of Being` resolves correctly.
  - `Max Richter - Richter: Autumn 1 (2022)` → "Elena & Lila"; `Max Richter - Autumn 1` works.
  - `Fireplace Studio - Calm Campfires Sounds` → "Burning Campfires Sound".
  - `Angèle Dubeau - Autumn Music 2` → "The Journey, not the Destination".

  Each needed another search-and-dry-run round. A dry-run warning when the resolved title
  shares little with the query's title would catch these without a human reading every row.
- **The same query resolves to different tracks on different runs.** In back-to-back sync
  dry-runs, `Max Cooper - The Missing Piece` resolved once to "Perpetual Motion (Edit)" and then
  correctly, and `Crackling Flame Sound` resolved once to an hour-long track (making the
  Wind-down 67:57). A plan that dry-ran clean can therefore sync different tracks. Pinning
  each query's resolved videoId from the dry-run, and having the live run reuse it, would make
  the dry-run trustworthy.
  Dropping the dash only made it less frequent: `Max Cooper The Missing Piece` was right in
  13 of 13 direct tries but still came back as "Perpetual Motion (Edit)" in a later dry-run.
  One live sync was blocked (no change made) because a wrong hit pushed a track past the 50:00
  boundary. The working routine was dry-run, sync only when every row is right, then
  `--show` to check, which is what pinned videoIds would make unnecessary.
- **Near-identical artist names collide.** `Algal Bloom III. Break` resolved to "Algae Bloom -
  Red Tide" (psy-trance) 8 of 8 times; adding the release name (`Algal Bloom Break Interval
  Music`) fixed it.
- **Short artist names lose to pop hits.** `Gas - Pop 1` and `GAS - Pop 1 (Remastered)` resolve
  to Lady Gaga; only `Wolfgang Voigt Gas Pop 1` (artist's real name) finds it.
- **`analyze_tracks.py` misreads videoIds that start with `-`** (e.g. `-X4JPBx0Ez0`) as options
  and exits with "unrecognized arguments". Passing `--` before the tracks works around it;
  the help text doesn't mention this.

## Audio checks

- **Field recordings' arousal scores are noise, and they trip the Build arc check.** An
  opening leaves-underfoot recording scored arousal 4.6, higher than the strings tracks after
  it, so the rising-trend check warned (+0.09) on a Build that climbs 3.7 → 4.6 from track 2
  on. The session already treats water/rain textures' voice scores as unreliable; arousal on
  `Field Recording`-styled tracks looks similar. Consider leaving them out of the arc trend.
