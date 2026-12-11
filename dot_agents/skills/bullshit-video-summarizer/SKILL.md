---
name: bullshit-video-summarizer
description: >-
  Summarize long-form, clickbait, or info-dense online videos into a de-fluffed
  core takeaway and chronological timeline using yt-dlp metadata/chapters, local
  faster-whisper transcription, and timestamped frame contact sheets for
  on-screen text, bills, and dates.
disable-model-invocation: true
---

# Bullshit Video Summarizer

Long-form vlogs, commentary, and clickbait-titled videos bury a small core of real facts under filler, dramatic pacing, and silent on-screen graphics. Your goal is to extract the true substance quickly and accurately by combining **metadata triage**, **local speech transcription**, and **targeted visual inspection**, without burning context on full-frame dumps or redundant downloads.

Keep temporary downloads, extracted audio, and image sheets in a scratch directory (or the current scratch workspace) rather than polluting source repositories. Write the final summary in the user's language.

## 1. Triage Metadata Before Downloading

Start by inspecting the target URL with `yt-dlp --dump-single-json --no-playlist` (resolving short links first if needed). Inspect `title`, `uploader`, `duration`, `upload_date`, `description`, `chapters`, `subtitles`, and `automatic_captions`:

- **Chapters** often reveal the creator's own structural outline and exact transition timestamps.
- **Existing subtitles**: If usable creator subtitles or clean auto-captions exist, download them (`--write-subs` / `--write-auto-subs`) and verify quality before spinning up local ASR.
- **Compact video download**: When visual verification or local transcription is needed, download an efficient video+audio format (e.g., 720p H.264/AV1 + best m4a) alongside `--write-info-json`. Avoid 4K downloads unless fine text inspection strictly demands it.

## 2. Local Speech Transcription

When subtitles are unavailable or low quality, extract a 16 kHz mono 16-bit PCM WAV via `ffmpeg`:

```bash
ffmpeg -y -i video.mp4 -vn -acodec pcm_s16le -ar 16000 -ac 1 audio.wav
```

Run [scripts/transcribe.py](scripts/transcribe.py) inside an isolated `uv` virtual environment with `faster-whisper` (adding `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` when an NVIDIA GPU is present; `PyAV` is also needed if you plan to run visual extraction):

- **Why PCM via `wave` + `numpy`**: Passing a raw file path to `faster-whisper` calls `av.open(..., metadata_errors=...)`, which fails on newer `PyAV` releases. Decoding via `ffmpeg` and reading PCM frames in Python avoids that incompatibility completely.
- **Language & prompt**: Pass `--language` when known and `--prompt` with domain terms (e.g., mixed-language jargon) to improve proper-noun and terminology accuracy.
- **Speech-gap report**: `transcribe.py` flags long silent or music-only gaps (`>15s` by default). Treat those gaps as primary leads for silent on-screen text, date cards, bills, or checklists.

## 3. Targeted Visual Verification

Audio transcripts miss crucial context in edited videos: itemized bills, date watermarks, countdown cards, screen-recorded to-do lists, and on-screen disclaimers that clarify—or contradict—spoken claims.

Use [scripts/extract_sheets.py](scripts/extract_sheets.py) to inspect the video visually in compact contact sheets rather than reading dozens of individual frames:

- **Why `PyAV` + `ffmpeg` rawvideo**: Some Linux builds of `ffmpeg` omit H.264/HEVC decoders, whereas `PyAV` wheels bundle full decoding support. Decoding in `PyAV` and piping `rgb24` frames to `ffmpeg`'s `drawtext` + `tile` filter works reliably and keeps token usage small.
- **Two-pass sampling**:
  1. Generate a coarse overview grid across the entire video (e.g., `--interval 12 --grid 4x5`) to spot visual transitions, chapter cards, and graphics.
  2. Run `--windows` with dense sampling (e.g., every 2–3 seconds across speech-gap windows, intro hooks, and endings) wherever cards or small text flash briefly.
  3. Only when small text in a contact sheet is illegible, use `--exact-timestamps` to seek and extract individual full-resolution frames.

Read the contact sheets with your file/image viewer and cross-check every number, date, and proper noun against the transcript (ASR frequently mishears homophones, currencies, and foreign terms).

## 4. Synthesize Without Fluff

Present the findings cleanly and factually, citing only dates, figures, and events directly observed in the metadata, transcript, or verified frames:

1. **Bottom Line / De-fluffed TL;DR**: Directly answer the title's hook or question in a few sentences. Distinguish verified substance from clickbait framing or speculation.
2. **Key Facts, Numbers & Breakdown**: Consolidate real figures (costs, itemized bills, durations, constraints) and note any nuance between spoken narration and on-screen details.
3. **Chronological Timeline**: Build a timestamped timeline (`MM:SS`) uniting chapter boundaries, spoken dates, and on-screen date/milestone cards so the user can follow the actual sequence of events—even when the video uses flashbacks or nonlinear editing.
