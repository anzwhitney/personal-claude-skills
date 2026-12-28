# Audio analysis (optional)

`scripts/audio.py` derives features from how a track actually sounds:
- it downloads the track's audio by videoId with yt-dlp;
- it analyzes the audio with Essentia: signal measures plus small pretrained TF models from
  essentia.upf.edu (CC BY-NC-SA, so personal use only);
- it caches the features by videoId and deletes the audio. **Audio is never kept**, only
  derived numbers.

Two consumers use it:
- `scripts/analyze_tracks.py` for curation (see its `--help` for the column meanings);
- `build_playlist.py` when the protocol has an `audio_policy`.

**Install:**

```bash
uv pip install --python ~/.local/share/yt-music-playlist/venv/bin/python -r requirements-audio.txt
# or, in a venv that has pip:  ~/.local/share/yt-music-playlist/venv/bin/pip install -r requirements-audio.txt
```

The venv must be Python 3.13 or older (see `ytmusicapi-guide.md` "Install").

- `essentia-tensorflow` is pinned to `2.1b6.dev1389`. It's the last release with cp39-cp313
  wheels for both macOS arm64 and linux x86_64; newer builds are cp314-only.
- The `deno` extra of `yt-dlp` provides the JS runtime YouTube extraction now needs.
- Models (~27MB) download and checksum themselves on first use into
  `~/.local/share/yt-music-playlist/models/`, verifying TLS against `certifi`'s CA bundle
  (python.org builds have none of their own) unless `SSL_CERT_FILE`/`SSL_CERT_DIR` is set.
- Without these packages installed, **cached tracks still work**: their features, the
  timeline columns and every `audio_policy` check. Only uncached tracks are left unanalyzed.
  `build_playlist.py` adds one "audio analysis unavailable" note giving the count.
  `analyze_tracks.py` prints the reason and exits 3. `--similar-to` needs the full install
  even for cached tracks, because it needs numpy.

**Keeping yt-dlp current:** YouTube changes often, and an old yt-dlp stops working. Before the first
analysis of a session on a home machine, run this from the skill's directory:

```bash
uv pip install --python ~/.local/share/yt-music-playlist/venv/bin/python \
  --exclude-newer "7 days" -P yt-dlp -r requirements-audio.txt
```

- `--exclude-newer` skips releases less than a week old, so a bad one has time to be caught.
  `-r requirements-audio.txt` keeps the essentia pin in force.
- The home worker uses the same venv. If `pgrep -f home/worker.py` finds it running, wait for it to
  finish first.
- If downloads are already failing, the fix may be in a newer release: run it again without
  `--exclude-newer`.
- Tell the user if the yt-dlp version changed. If the update itself fails, carry on with the
  installed version.

**Cost:**
- ~15-30s per uncached track, since download + analysis runs on CPU;
- instant on cache hits (`audio-features.json`, with similarity vectors in
  `audio-embeddings.json`, both under `DATA_DIR`: the private data repo when present, see
  `data-repo.md`);
- YouTube intermittently answers a stream request with 403; `fetch_audio` retries with backoff.

**Previews (when the full track can't be fetched):** yt-dlp is tried everywhere, cloud sessions
included, but YouTube often asks datacenter IPs to "sign in to confirm you're not a bot" (not
retried). After that or any other failed download, the analyzer prints the reason and falls back
to the track's **30-second Deezer preview**:
- it's matched by artist and title (the same check as track resolution) and a full length
  within 5 s of the YouTube Music track's, so another version isn't analyzed in its place. A
  bare videoId with no "Artist - Title" can't be matched, and stays unanalyzed;
- features are stored with `source: "preview"`, marked `(preview)` in tables and timelines.
  They come from 30 s mid-track, so every value is approximate. `loud_start`, `loud_end`,
  `loud_contour` and `voice_segments` are left out: transitions involving a preview skip the
  loudness check (`(preview: edges not checked)`) and voice flags carry no timestamps. Voice,
  arousal, mood, tempo and key checks still apply;
- they're cached like full analyses (so `datarepo.sh save` applies). A later `--refresh` on a
  machine where yt-dlp works replaces them with full ones (`source: "full"`). The reverse never
  happens: a refresh that can't fetch the full track keeps cached full features;
- `YTM_AUDIO_PREVIEW_FALLBACK=0` turns the fallback off; `YTM_FORCE_PREVIEW=1` skips yt-dlp
  (for testing). Cloud sessions need `api.deezer.com` and `*.dzcdn.net` allowed (`cloud.md`).

**The home queue:** a track that could only be previewed, or not analysed at all, is also
recorded in the data repo's `audio-queue/` (`scripts/audio_queue.py`), so a machine at home can
do the full analysis. `datarepo.sh save` sends it. To get tracks analysed ahead of time:
`analyze_tracks.py --queue TRACK...`, or `--queue --pools --protocol P` for the protocol's
candidate pools. Tracks already analysed or queued are skipped. `YTM_AUDIO_QUEUE=0` turns
automatic queueing off; without a data repo nothing is queued.

**The home worker** (`scripts/home/worker.py`) works through that queue, and through any track
cached only as a preview. Install it once on a Mac at home, from the main checkout:

```bash
bash ~/personal-claude-skills/.claude/skills/yt-music-playlist/scripts/home/install_worker.sh
```

- A launchd job checks the data repo every minute while the Mac is awake, logged in and **on AC
  power**. Unplugging stops it after the current track.
- Order: tracks queued by a session, then cached previews, then those queued ahead. It pushes the
  first result at once and then every 5 tracks (about 10-25 s per track).
- Limits: 40 tracks a run, 200 a day, 5 s between downloads, nothing over 30 minutes. A failed
  track is retried after 6 hours, 3 times at most. A bot check at home pauses it for 6 hours.
- It has its own clone in `~/.local/share/yt-music-playlist/worker/`; your checkout gets the
  results with `datarepo.sh pull` (preflight does that).
- It runs whatever the main checkout has, so keep that on `main` and up to date.
- `worker.py --status` shows what's waiting and what failed. `worker.py --retry-failed` forgets
  failures, e.g. after upgrading yt-dlp. Log: `~/Library/Logs/yt-music-playlist-worker.log`.
  Remove it with `install_worker.sh --uninstall`.
- It isn't tied to launchd: on an x86_64 Linux machine (or WSL2), run `worker.py` from cron or a
  systemd timer (untested).

**The analysed library:** `analyze_tracks.py --library --protocol P` lists every track that has
a full analysis and isn't used by a finalized playlist or banned, by rising arousal, with its
length and videoId. They need no download, so all checks work on them in any session. It also
counts them per segment by `arousal_range`; that's rough, since segments' ranges overlap.

**Features and what they're good for:**

| Feature | Meaning | Use |
|---|---|---|
| `voice_frac` | Share of ~2s frames with any voice, including wordless or sampled vocals | Catches what the lyrics lookup can't (e.g. Bonobo – Kerala ≈ 40%). **Unreliable**: it reads water, rain and lofi textures as voice (51–82% on fully instrumental tracks), so treat it as "worth a listen" and record the verdict (below). |
| `arousal` / `valence` | Energy and positivity, 1–9 | `arousal` is the default intensity measure for arcs. |
| `relaxed` / `sad` / `aggressive` / `danceable` | Mean class probabilities | **Coarse**: compare tracks with each other, don't read them as labels. |
| `styles` | Top Discogs styles | E.g. `Electronic/Ambient`, `Classical/Neo-Classical`. |
| `lufs` / `lra` | Integrated loudness / loudness range | |
| `loud_start` / `loud_end` | 75th-percentile short-term LUFS over the edge 30s | Transition checks. |
| `loud_contour` | 10-point contour | The shape of the track. |
| `onset_rate` | Events per second | Textural density. |
| `bpm` / `bpm_conf` | Tempo, confidence below 1.5 = unreliable | Unreliable is typical for ambient; tempo checks skip those. |
| `key` / `scale` | Shown as a Camelot code | 1 step = harmonically adjacent. |

- **Similarity** (`--similar-to`) is cosine similarity of the 400-d Discogs style activations.
  Raw effnet embeddings rated nearly everything ~0.7 alike in testing.
- It measures sound, not artist: Max Cooper's ambient "Order From Chaos" sits nearest Jon
  Hopkins and Stars of the Lid, not his own techno.

**Transitions and playback normalization:**
- YouTube Music turns tracks louder than about -14 LUFS down to that level and never boosts
  quieter ones. Transition loudness is therefore computed on the normalized playback level
  (`playback_normalization_lufs`, null = raw).
- The transition measure is **loudness rise**: the next track's `loud_start` minus the
  previous track's overall (integrated) level, both normalized.
- The previous track's *overall* level is used, not its last seconds. After a fade-out, a
  normal start isn't jarring, and drops into a quiet intro are routine in hand-curated
  sessions. A track that opens clearly louder than what came before *is* jarring, so only
  rises are checked.

**`audio_policy` keys** (defaults from `build_playlist.AUDIO_POLICY_DEFAULTS`; `null` turns a
check off):
- `voice_flag_frac` (0.35): flag any track with at least this share of voice frames.
  - It's advisory only: cleared per track via the plan's `vocal_ok`, and skipped for the
    `vocal_policy` exception slot.
  - **Your verdicts override it.** After listening, record one with
    `analyze_tracks.py --mark-voice salient|ok|clear TRACK...`. `salient` flags the track
    whatever its score; `ok` means no voice, or only unobtrusive background, and silences the
    flag. Verdicts live in `voice-verdicts.json` under `DATA_DIR` (the data repo), keyed by
    videoId. A track without its own verdict inherits one from another upload of the same
    recording (same `ytm.track_key()` and length; see `exclude-lists.md`).
  - No threshold separates real voice from texture. In testing, Kerala (40%) scored below
    four fully instrumental tracks (51–82%). Background voices that are fine for a session
    scored 25–35%. 0.35 only cuts down the flags you have to check.
  - Confirmed lyrics text stays under `vocal_policy`'s block/flag rules.
- `max_loudness_rise_lu` (null), `max_arousal_jump` (null), `max_tempo_ratio` (null): warn on
  adjacent-track changes above these. Tempo is compared after folding out half and double time,
  and only when both `bpm_conf` >= `min_bpm_confidence` (1.5).
- `arc_metric` (`"arousal"`), `arc_tolerance` (1.0) and `arc_min_correlation` (0.3): check
  segments marked with an `arc`.
  - `rising` warns on any single step down larger than `arc_tolerance`.
  - It also warns when the segment's rank correlation with track order is below
    `arc_min_correlation`, i.e. the overall trend barely rises.
  - `falling` is the mirror image.
  - The trend test deliberately tolerates dips. Hand-curated Builds typically settle for a few
    tracks before climbing.
- `arc_exclude_styles` (`[]`): style substrings (case-insensitive, e.g. `"Field Recording"`).
  A track whose top two styles (the ones the timeline shows) contain one is left out of both
  arc checks, with one advisory per segment naming the skipped tracks. Field recordings'
  arousal scores are noise: a leaves-underfoot opener scored 4.6, above the strings after it,
  and sank the trend of a Build that climbed 3.7 → 4.6.
- `playback_normalization_lufs` (-14): see above.

Every audio issue is **advisory**, never blocking, and so is an "audio unanalyzed" track
(e.g. a failed download). `--no-audio-check` skips the whole thing for fast iteration.
