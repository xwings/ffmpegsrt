---
eatmycode_version: "2.1.0"
---
# Transcribe

Owner: [Project architecture](../../ARCHITECTURE.md)

Read when: touching `ffmpegsrt/transcribe.py`; changing Whisper decode options, when a cue starts, ends or splits, model loading, compute types, CUDA runtime handling, or progress reporting.

## Responsibility and Status

Turns extracted audio into timed source-language cues locally with faster-whisper on CTranslate2, no torch. Decides where each cue begins and ends. Also owns the CUDA runtime shim and the translation of loader errors into actionable messages.

Status: `done`. Evidence: `TestTranscribe` (9 tests) covers cue timing, splitting and filtering against a stand-in model, and that the installed faster-whisper can read a WAV; `small`, `large-v2` and `large-v3` ran on films with official subtitles, on CPU and CUDA (faster-whisper 1.2.1).

## Code Map

| Path / symbol | Role |
| --- | --- |
| `ffmpegsrt/transcribe.py:17` `KNOWN_MODELS` | Help text only; any local path or CTranslate2 repo id also works. |
| `ffmpegsrt/transcribe.py:24-45` | The timing and filter thresholds, each with the reason for it. |
| `ffmpegsrt/transcribe.py:54` `_CUDA_SONAMES` | cuBLAS, cuBLASLt, cuDNN, in dependency order. |
| `ffmpegsrt/transcribe.py:72` `preload_cuda_libraries` | `ctypes.CDLL(..., RTLD_GLOBAL)` from `site-packages/nvidia/*/lib`; failures ignored. |
| `ffmpegsrt/transcribe.py:109` `_explain` | Maps loader, out-of-memory and no-device messages to the `pip install` or `--device cpu` fix. |
| `ffmpegsrt/transcribe.py:141` `default_compute_type` | `int8` on CPU, `float16` otherwise. |
| `ffmpegsrt/transcribe.py:151` `_suppressed_tokens` | faster-whisper's default token ban, minus brackets and `♪`. |
| `ffmpegsrt/transcribe.py:172` `_split_at_pauses` | One segment's words into cues, cut where the voice pauses. |
| `ffmpegsrt/transcribe.py:192` `_settle` | Joins a repeated sound, then sets how long each cue stays up. |
| `ffmpegsrt/transcribe.py:229` `transcribe` | Loads the model, decodes lazily, filters, returns `Transcript` (`:220`). |
| `test/test_units.py:313` `TestTranscribe`, `:580` `test_default_compute_type` | The offline tests; `_transcribe` (`:319`) fakes `faster_whisper` in `sys.modules`. |

## Local Conventions

Root baseline suffices. `faster_whisper` is imported inside `transcribe()` so the rest of the tool works without it. Do not import torch or add a GPU-detection library.

## Contracts and Invariants

- **Input**: an audio path (mono 16 kHz PCM from [Media](media.md) is ideal), ISO 639-1 code or `None` for detection, model name, `device` in `cpu|cuda|auto`, optional compute type, beam size, VAD flag, `on_progress(cue, duration)`.
- **Output**: `Transcript(cues, language, language_probability, duration)`. Cues are in order and never overlap. Zero cues raises `TranscriptionError` ("no speech was recognised").
- **Cues follow the voice, not the segment.** A segment's own times run on through silence, and under VAD can land beyond the audio that was removed, which left a line on screen for minutes. Cues take the times of their words and are cut at gaps over `_PAUSE_SEC`. `_settle` then holds each for `_LINGER_SEC` past its last word and at least `_MIN_CUE_SEC`, but never into the next. If that would leave less than `_FLICKER_SEC`, the next cue starts late instead.
- **Sound markers may be written.** faster-whisper bans `[`, `(` and `♪` by default (`suppress_tokens=[-1]`). With that ban no transcription can produce a sound tag, and Whisper writes made-up dialogue over a scream or a score instead. The rest of the ban stays.
- **Dropped before it becomes a cue**: empty text; a `_NOTHING` label such as `[BLANK_AUDIO]`; dialogue whose segment looks like no speech and scores poorly (`_NO_SPEECH_PROB`, `_NO_SPEECH_LOGPROB`). Sounds are exempt from the last, because scoring as no speech is right for them.
- **`condition_on_previous_text=False`** (`ffmpegsrt/transcribe.py:287`) is deliberate: context carry-over is the usual cause of one line repeating for minutes on a feature.
- **CUDA shim**: on any non-CPU device the wheels' shared objects are preloaded before `WhisperModel` is built. CTranslate2 loads CUDA libraries at the first GPU op, mid-iteration, so the decode loop has its own `RuntimeError` handler (`:315`).
- **VAD is off by default** (`--vad` enables). It removed the sounds, and with them a third or more of the official lines in two films with a continuous score. `hallucination_silence_threshold` and the no-speech filter now do its other job, keeping made-up lines out of music.
- **Failures** raise `TranscriptionError(FfmpegSrtError)` with `_explain` appended; a missing import names `requirements.txt`.
- **Performance**: `small` on CPU runs at roughly real time; a feature film is an hours-long job. Without VAD all of the audio is decoded: 1.3 times the work on dense dialogue, 3 times on five minutes with little talking. Progress is one callback per cue; the caller throttles.

## Dependencies and Boundaries

Incoming: [CLI](cli.md). Outgoing: `faster_whisper` (lazy; also its `Tokenizer`, for the token ban), PyAV through it, `ffmpegsrt/srt.py` for `Cue`, `ffmpegsrt/errors.py`, and `sound.detect` ([Subtitles](subtitles.md)) to tell a sound from a line. Marking and unwrapping sounds stays with `sound.classify`, which the CLI calls: cues leave here with brackets on and `sound=False`.

`requirements.txt` caps `av<19`: faster-whisper 1.2.1 passes `av.open` a `metadata_errors` argument that PyAV 19 removed. The fix is merged upstream (SYSTRAN/faster-whisper#1495) but unreleased; swap the cap for a floor on that release once it is out.

## Change Guide

| Change trigger | Inspect / extend | Required docs / checks |
| --- | --- | --- |
| New decode option | `transcribe` kwargs, then a flag in [CLI](cli.md) `build_parser` | `TestGetCues` asserts `vad_filter` is passed; extend it |
| When a cue starts, ends or splits | The constants, `_split_at_pauses`, `_settle` | A `TestTranscribe` case; measure on a film that has official subtitles |
| New CUDA library or version | `_CUDA_SONAMES` order, `_explain` patterns | `README.md` GPU section; `requirements.txt` comment |
| Model list | `KNOWN_MODELS` | `--help` output |
| Splitting, joining or dropping cues after `transcribe()` returns | Breaks the cue contract: read [Translate](translate.md) first | Root System Design |

## Verification

```sh
python3 test/test_units.py                          # TestTranscribe ok; skips one test without faster-whisper
python3 -c "from ffmpegsrt import transcribe as t; print(t.default_compute_type('cpu'), t.default_compute_type('cuda'))"   # int8 float16
python3 -c "import faster_whisper; print('ok')"     # ok, once requirements.txt is installed
```

Real recognition: `./test/run_test.sh` reports `asr      : N cues` with `N > 0`; see [End-to-end test](../topics/end-to-end-test.md). Needs a model download and user-supplied media.

## Known Gaps

- An error `model.transcribe` raises before its first segment, such as audio it cannot open, prints a traceback: only model loading and the decode loop are wrapped.
- `_explain` and the CUDA shim have no offline test; `TestTranscribe._transcribe` could raise from its stand-in model.
- Decoding is not repeatable: windows Whisper is unsure of are retried with random sampling, so labels and doubtful lines differ from run to run.
- `large-v3` hardly ever writes a sound label; `large-v2`, `medium` and `small` do.
- A sound Whisper does not write down gets no tag; there is no separate sound classifier.
- `--device auto` is passed through; `default_compute_type("auto")` returns `float16` without checking for a GPU.
- With VAD on, the progress callback jumps across long silences rather than climbing.
