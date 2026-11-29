# video-subtitle — Reference

Loaded on demand from [SKILL.md](SKILL.md) when the situation calls for it. The main skill file is the pipeline skeleton; this file holds the details you consult only when something needs explaining or cook isn't available.

## Why cook exists

The pipeline used to be a wall of `ffmpeg` / `yt-dlp` / `python subtitles.py ...` commands that the agent hand-assembled every run. Three classes of bugs recurred:

1. **Shell escaping traps** — Windows paths with `C:` break ffmpeg's `ass` filter (it parses `:` as an option separator); backslashes get eaten by PowerShell; `--dump-json > file.json` stdout redirects silently swallowed downloads.
2. **Hand-assembly drift** — the agent forgets a flag, picks the wrong template variable, renames the wrong file.
3. **No mechanical completion check** — "the agent feels done" shipped without `cover.jpg`, without `cloud-srt/`, with translation drift the agent couldn't see.

[`cook`](https://github.com/ChHsiching/video-cook) is the single place where commands are assembled. Each step's completion criterion becomes "cook exit 0", which is checkable.

The stage code (`transcribe.py`, `subtitles.py`) ships inside the cook package (`stages/subtitle/`). Install cook with `pip install video-cook[all]`; there is no separate script install.

## The shared environment — why this design exists

cook CLI and whisperx must live in one persistent shared Python environment, not a per-project venv. The reason is `cook transcribe`: it runs its detached transcription subprocess via `sys.executable` (the Python cook itself is running in), and that subprocess imports whisperx. So whisperx must be importable from cook's Python. If you let users `pip install video-cook[transcribe]` into a project-local venv, cook (running from a different Python) won't see it — doctor will report whisperx missing forever.

The shared environment solves this: one venv, one install of cook + whisperx + torch (~2GB), every video project reuses it by invoking that venv's cook binary. SKILL.md Step 0 has the agent resolve or create this environment automatically. The user never manages venvs.

Model caches are also shared across projects for free — whisperX uses `~/.cache/huggingface/hub/` (medium ~1.5GB, large-v3 ~3GB) and wav2vec2 alignment `~/.cache/torch/hub/`, both persistent and per-user (not per-venv).

`cook doctor` reports the shared environment's state as JSON: `ffmpeg`, `node`, `yt_dlp`, `whisperx`, `torch` (+ `cuda_available`, `device`). doctor never exits non-zero — it surfaces gaps via the `issues` list for the agent to act on.

## Manual fallback (running without the shared environment)

If for some reason you must run the stage modules directly without the `cook` entry point, you are responsible for picking a Python that has whisperx installed:

- Check candidate venvs in order: `$VIDEO_TOOLS_VENV`, `~/.venvs/video-tools/`, project-local `.venv/`.
- Run `python -c "import whisperx"` against each. Reuse the first that imports cleanly.
- Only install fresh if none found — torch is ~2GB, reuse aggressively.
- ffmpeg: `ffmpeg -version`. Required for extract + burn + cover. If missing, ask the user (don't try to install it on Windows yourself).
- yt-dlp: `python -c "import yt_dlp"`. If missing, `pip install yt-dlp`.

## GPU detection — determines compute_type

`cook transcribe --compute auto` handles this automatically. The decision tree:

- **CUDA available (NVIDIA GPU)**: `device=cuda`, `compute_type=float16` — much faster, same accuracy.
- **No CUDA (CPU only, including AMD GPUs)**: `device=cpu`, `compute_type=float32` — most accurate on CPU.
  - **Never `float16` on CPU** — crashes with `ValueError: Requested float16 compute type, but the target device or backend do not support efficient float16 computation`.
  - **Never `int8`** — quantizes and loses accuracy (e.g. "How we doing" → "How are we doing").

AMD GPUs (e.g. RX 6750 XT) are NOT usable by PyTorch/CUDA on Windows. A machine with only an AMD GPU or integrated graphics is CPU-only.

Note: a historical `transcribe.py` hardcoded `device="cpu"` in three places, so even passing `float16` would crash. `cook transcribe` parameterizes device based on the auto-detection above.

## `--detach` mode — running long tasks without a shell timeout

Background Bash tasks in some agent environments have a ~10 minute timeout. whisperX transcription and ffmpeg encoding both exceed this for long videos.

**Never chunk the audio or video to work around the timeout** — chunking destroys transcription quality (sentences cut at boundaries) and creates ASS timestamp misalignment in burned video. whisperX uses 30-second sliding windows internally; let it process the entire file in one call.

`cook transcribe` and `cook burn` run in the **foreground by default** (blocking, JSON summary on completion — the right mode when an outer task manager supervises). Pass `--detach` when running straight from a shell with a timeout; Cook's `_detach()` helper:
- **Windows**: launches via PowerShell `Start-Process -WindowStyle Hidden -RedirectStandardOutput/RedirectStandardError`, returns immediately with PID.
- **Unix**: launches via `subprocess.Popen(start_new_session=True)` (equivalent to `setsid`), returns immediately with PID.

After a detached launch, the JSON output gives you `log` and `err_log` paths plus a `done_marker` string. Poll the log until it contains the done marker (e.g. `[transcribe] done.` or ffmpeg's final bitrate line). If the PID dies without the marker ever appearing, the run failed: read the log tail (dub stages print `Stage N FAILED`/`Stage N ABORTED`) — do not wait on a marker that will never come.

## Raw commands cook runs internally

If cook is not installed or you need to debug what it's doing, here are the underlying commands.

### Step 1 — audio extraction (cook extract)
```
ffmpeg -y -i <raw.mp4> -vn -ac 1 -ar 16000 -c:a pcm_s16le <audio.wav>
```

### Step 2 — transcription (cook transcribe)
```
python <cook-pkg>/stages/subtitle/transcribe.py <audio.wav> <output.en.srt> [model_size] [compute_type] [language]
```
`<skill>` is this skill's folder. Use the absolute path — the user's video may be anywhere on disk.

Linux/macOS nohup wrapper (cook does this internally on Unix):
```
nohup python <cook-pkg>/stages/subtitle/transcribe.py <audio.wav> <output.srt> large-v3 float32 > <log> 2>&1 &
```

### Step 4 — subtitle processing (cook subtitles)
```
python <cook-pkg>/stages/subtitle/subtitles.py shorten <en.srt> <en.short.srt> --lang en
python <cook-pkg>/stages/subtitle/subtitles.py shorten <zh.srt> <zh.short.srt> --lang zh --max-zh 56
python <cook-pkg>/stages/subtitle/subtitles.py merge-short <en.short.srt> <en.merged.srt> --min-dur 1.2 --max-len 160 --lang en
python <cook-pkg>/stages/subtitle/subtitles.py merge-short <zh.short.srt> <zh.merged.srt> --min-dur 1.2 --max-len 56 --lang zh
python <cook-pkg>/stages/subtitle/subtitles.py biliteral <en.merged.srt> <zh.merged.srt> <bilingual.srt>
python <cook-pkg>/stages/subtitle/subtitles.py ass <bilingual.srt> <bilingual.ass>
# bottom-bar variant:
python <cook-pkg>/stages/subtitle/subtitles.py ass <bilingual.srt> <bilingual.bar.ass> --bottom-bar 180
```

### Step 5 — burn (cook burn)
```
# overlay
ffmpeg -y -i <raw.mp4> -vf "ass=<bilingual.ass>" -c:v libx264 -preset faster -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart <cooked.mp4>
# bottom-bar (pad frame first, then burn ASS whose PlayResY already accounts for the bar)
ffmpeg -y -i <raw.mp4> -vf "pad=iw:ih+180:color=black,ass=<bilingual.bar.ass>" -c:v libx264 -preset faster -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart <cooked.bar.mp4>
```

The audio stream is transcoded to AAC (`-c:a aac -b:a 192k`), not copied — source videos often carry Opus, and Opus inside mp4 breaks iMovie/QuickTime/小红书 ("unsupported audio format").

## The ass-filter path gotcha

Two ways Windows paths break ffmpeg's `ass` filter:

1. **Drive letter `C:`** — the filter parses `:` as an option separator. `ass=C:\path\to.ass` fails.
2. **Backslashes** — PowerShell and ffmpeg's command-line parsing can eat `\` in `ass=path\to.ass`, producing `assto.ass`.

Defence: **run ffmpeg from the directory containing the ASS and pass just the bare filename** (`ass=file.ass`). Never any path with a slash, backslash, or drive letter. `cook burn` does this automatically — it sets `cwd` to the subtitle/ directory and uses the bare ASS filename.

If you must run ffmpeg by hand and hit this, copy the ASS to the current directory first, or use the `subtitle/` directory as cwd.

## Why cook subtitles copies merged SRTs instead of running `subtitles.py split`

The old Platform notes said to produce single-language SRTs by running `subtitles.py split <bilingual.srt> <zh.srt> <en.srt>`. This has a subtle bug:

`biliteral` (Step 4's merge) takes a fast pairwise path when cue counts match, but falls back to a **timestamp-union** path when they don't (which is the normal case — translators legitimately merge short cues, so en and zh rarely have equal counts after merge-short). In union mode, when a timestamp has content in only one language, that single-language line gets inserted into the bilingual SRT as-is.

`subtitles.py split` then mechanically assigns "line 0 of each cue = zh, line 1 = en". When a cue has only an English line (because zh was empty at that timestamp), split puts that English line into `zh.srt`. Result: `zh.srt` contains English cues. Real-world observed: 21 cues in `zh.srt` were pure English, some up to 87 chars.

`cook subtitles` fixes this by **copying `transcript/<name>.{zh,en}.merged.srt` directly to `cloud-srt/{zh,en}.srt`**. These merged files are already clean single-language, already shortened, already merge-shorted, already within length limits. No split step, no cross-language leak.

If you need to run without cook: `cp transcript/<name>.zh.merged.srt cloud-srt/zh.srt` and `cp transcript/<name>.en.merged.srt cloud-srt/en.srt`. Don't run `subtitles.py split`.

## Platform upload notes

Consult when the user asks about uploading, or when authoring Step 6's upload.md.

### Bilibili cloud subtitles
- Only accepts SRT, one language per upload.
- Use `cloud-srt/zh.srt` and `cloud-srt/en.srt` (produced by Step 4). Upload each separately.
- Filenames must be simple (`zh.srt` / `en.srt`) — multi-dot names like `name.zh-cloud.srt` can cause issues.
- Files are no-BOM, no-empty-cue (subtitles.py's `write_srt` guarantees this).

### Length limits
- Bilibili: ~45 Chinese chars / ~90 ASCII per cue. The pipeline enforces this via display-width units (`wlen`: CJK=2, ASCII=1); zh cues target ≤56 width units (≈28 CJK chars), split by `shorten` into single-line cues.
- 小红书 pinned-comment description: ≤300 characters. Count = every character including spaces and punctuation (how the platform counts). Compress if over.

### Chapter limits
- Bilibili chapter field: max 10 chapters, `HH:MM:SS` timestamps, names ≤11 characters.
- 小红书 chapter field: max 15 chapters, same format.
- YouTube: no hard chapter limit, keep reasonable.
- Pinned-comment chapter list (separate product): full detailed list, names have no length limit.

### Hard-burned MP4 vs soft subs
- Hard-burned (`cooked/<name>.cooked.{,bar.}mp4`): works everywhere, no toggle. Use on platforms that don't support soft subs, or when you want the subtitle style locked in.
- Soft subs (`cloud-srt/*.srt` + raw video): use on platforms that support soft subs (Bilibili cloud subtitles, YouTube). Lets viewers toggle subtitles and pick language. Smaller upload (raw video is unchanged), but the subtitle style is platform-controlled.

Hand the user both at upload time — they decide per platform.

## Second-witness word check

"That can't be what he said" is not evidence against a transcript line. One run changed three lines on context alone (wipe code → vibe code, treachery → drudgery, a sentence added from a single model's hearing) and every change was wrong; the re-listen below found eleven real mishearings the first audit had passed, two with the opposite meaning (can/can't, didn't/did). Re-listen before editing a phrase the web cannot settle.

- **All three non-Whisper models, each over the whole file, aligned to the transcript.** Cohere Transcribe, Parakeet TDT 0.6B v2 and Qwen3-ASR 0.6B all run on CPU through sherpa-onnx; an AMD GPU needs no CUDA. A line changes when two of the three agree against it. One model alone keeps the transcript as it is. Short clips hallucinate, so alignment comes first and clips serve only the lines it flags.
- **A doubtful word gets a clip re-listen, then a start/end sweep** (about forty cuts over the word with 1.5 s of context on each side). A reading that shows up in under a third of the cuts is unstable. It stays out of the transcript and goes into `asr-fixes.md` as heard-but-unclear.
- **A prompt that names the candidate is not a witness.** Whisper given the word as a hint follows the hint; so does a small model asked about a word it never heard.
- **Proper nouns are a separate check.** The models normalize rare names to common ones (three of them agreed on "Astro" for OpenAI's Astra). Search the official spelling for every capitalized name, whatever the models heard.

## Length and counting rules (summary)

| Product | Limit | Counter |
|---|---|---|
| Chinese cue (`zh.srt`, `cloud-srt/zh.srt`) | target 56 / ceiling 64 width units (≈28/32 CJK chars) | display width (CJK=2, ASCII=1 via `wlen`) |
| English cue (`en.srt`, `cloud-srt/en.srt`) | target 160 / ceiling 184 width units (2 wrapped ASS lines; `MAX_EN` and its ×1.15 exemption) | display width (CJK=2, ASCII=1 via `wlen`) |
| 小红书 short description | ≤300 chars | every character incl. spaces+punctuation |
| Bilibili chapter field name | ≤11 chars | characters |
| 小红书 chapter field name | ≤11 chars | characters |
| Bilibili title | ~30 chars | characters |
| 小红书 title | ≤20 chars | characters |
