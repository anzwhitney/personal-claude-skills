# ketamine-infusion-playlist: usage feedback

From a first run on a fresh machine (2026-12-03) that built "Ketamine — Autumn Forest". Most
items are about the shared `yt-music-playlist` engine the skill drives. Search-resolution
problems are in [yt-music-playlist.md](yt-music-playlist.md).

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

## Audio checks

- **Field recordings' arousal scores are noise, and they trip the Build arc check.** An
  opening leaves-underfoot recording scored arousal 4.6, higher than the strings tracks after
  it, so the rising-trend check warned (+0.09) on a Build that climbs 3.7 → 4.6 from track 2
  on. The session already treats water/rain textures' voice scores as unreliable; arousal on
  `Field Recording`-styled tracks looks similar. Consider leaving them out of the arc trend.
