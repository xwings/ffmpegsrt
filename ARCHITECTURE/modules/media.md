---
eatmycode_version: "2.1.0"
---
# Media

Owner: [Project architecture](../../ARCHITECTURE.md)

Read when: touching `ffmpegsrt/media.py` or `test/make_sample.sh`; changing ffmpeg/ffprobe invocations, trimming, audio extraction, encoder settings, GPU encoding, or burned-in subtitle style.

## Responsibility and Status

Every shell-out to ffmpeg and ffprobe: tool detection, probing, cutting the working clip, extracting recogniser audio, and burning subtitles in with libass. Each operation that writes a file checks that it is not empty rather than trusting the exit code alone.

Status: `done`. Evidence: `TestMediaHelpers` (5 tests) pass and the synthetic burn-in below yields an `hevc` video plus `aac` audio stream on both encoders. Non-goals: no GPU encoder other than NVIDIA's, no GPU decoding, no arbitrary ffmpeg passthrough, no audio-stream selection.

## Code Map

| Path / symbol | Role |
| --- | --- |
| `ffmpegsrt/media.py:15` `DEFAULT_FONT` | `Droid Sans Fallback`: covers CJK, which libass's DejaVu default does not. |
| `ffmpegsrt/media.py:22` `_NVENC` | NVIDIA encoder arguments, shared by the check and the burn-in. |
| `ffmpegsrt/media.py:55` `require_tools` | First call in `cli.run`; a missing tool raises `MediaError` with an install hint. |
| `ffmpegsrt/media.py:65` `_run` | Runs an argv list; on failure raises `MediaError` with the last 12 stderr lines. |
| `ffmpegsrt/media.py:74` `probe` | `ffprobe -of json`; returns `MediaInfo` with duration, `has_video` and the **first** audio stream. |
| `ffmpegsrt/media.py:116` `extract_audio` | Mono 16 kHz `pcm_s16le`; `-ss` precedes `-i` for keyframe seeking. |
| `ffmpegsrt/media.py:155` `trim` | Re-encodes the clip (libx265, `veryfast`, crf 18) so the cut lands exactly on `start`. |
| `ffmpegsrt/media.py:202` `escape_filter_path`, `:217` `build_force_style`, `:273` `burn_in` | Filtergraph escaping, the ASS style string, the burn-in encode. |
| `ffmpegsrt/media.py:242` `gpu_problem` | Encodes one frame on the GPU. Returns `None`, or the line of ffmpeg's stderr that says why it cannot. |
| `test/test_units.py:567` `TestMediaHelpers` | Escaping, style, that trim and burn-in emit 10-bit HEVC tagged `hvc1` on either encoder, and that the CLI burns in on the GPU unless the check fails. |

## Local Conventions

Root baseline suffices. Commands are argv lists, never a shell string; those that write a file start `ffmpeg -y -v error`. Every non-obvious ffmpeg choice carries a docstring saying why (`ffmpegsrt/media.py:123`, `:164`, `:285`).

## Contracts and Invariants

- **Trim re-encodes on purpose.** `-c copy` can only cut on a keyframe and would drift the cut by up to a GOP, desyncing every cue (`ffmpegsrt/media.py:170`). Trim and burn-in both write 10-bit HEVC (`yuv420p10le`, `-tag:v hvc1`; NVENC takes it as `p010le`) so a re-encode of a re-encode does not compound 8-bit error and the mp4 plays in QuickTime; `test_video_is_encoded_as_10_bit_hevc` pins this.
- **Burn-in encodes on the GPU when it can.** The CLI calls `gpu_problem` just before the encode and passes the answer as `gpu`; any failure means libx265 and a log line with the reason. The check encodes a frame of the film itself, so it also catches a picture size NVENC refuses. It runs at `-v warning`, because NVENC gives some reasons only as warnings, and with `-max_error_rate 1`, so that a damaged opening is not taken for a GPU fault.
- **`_NVENC` uses `constqp`, not `vbr -cq`.** With `-cq` alone the driver caps the bitrate (measured 10 Mb/s at 1920x800, 24 Mb/s at 3840x1600) whatever the quality asked for, and a `-maxrate` high enough to lift the cap raises the HEVC level players check. QP takes `--crf` unchanged: on seven clips from 720x300 to 1920x800 it was within 0.4 dB SSIM of x265, in files 4 to 27% larger. A soft 480p clip (`test/sample.mp4`) was 2.1 dB lower at the same size, and no NVENC setting tried recovered half of that. `preset` is for x265 only: p4 to p7 give the same picture, and p1 a file two thirds larger.
- **Burn-in re-encodes video, stream-copies audio**, adds `+faststart`. The SRT path is resolved and escaped before entering the filtergraph: `\`, `:` and `'` are neutralised (`:210`). A comma in the path is not escaped and fails silently.
- **Extraction** uses `-map 0:a:0?`, which tolerates a missing stream, so the empty-file check afterwards is the real failure detector.
- **Probe** takes the first `codec_type == audio` stream; `AudioStream.language` is filled from tags and never read.
- **Style** (`build_force_style`): white fill, dark outline 1.6, shadow 0.6, bottom centre, `MarginV` 28; font and size come from `--font` and `--font-size`.
- **Failures** raise `MediaError(FfmpegSrtError)`. `subprocess.run` has no timeout, so a wedged ffmpeg hangs the run. A GPU encode that fails after the check passed is an error; it is not retried on the CPU.

## Dependencies and Boundaries

Incoming: [CLI](cli.md) only. Outgoing: `ffmpegsrt/errors.py` and the `ffmpeg`/`ffprobe` binaries. Its audio feeds [Transcribe](transcribe.md); its burn-in consumes the file [Subtitles](subtitles.md) wrote. `test/make_sample.sh:38` repeats the trim encoder flags in bash; change both together.

## Change Guide

| Change trigger | Inspect / extend | Required docs / checks |
| --- | --- | --- |
| Encoder, pixel format or tag | `trim`, `burn_in`, `_NVENC`, `test/make_sample.sh:40` | `test_video_is_encoded_as_10_bit_hevc`; the log text at `ffmpegsrt/cli.py:230` and `:234` |
| Subtitle appearance | `build_force_style`, `DEFAULT_FONT` | `test_force_style_carries_font_and_size`; synthetic burn-in |
| Audio stream choice | `probe`, the `-map` in `extract_audio` | The flag belongs in [CLI](cli.md) |
| New ffmpeg operation | Follow `_run` plus the non-empty output check | A `TestMediaHelpers` case with `_run` stubbed |

## Verification

```sh
python3 test/test_units.py                                          # TestMediaHelpers ok
python3 -c "from ffmpegsrt import media; media.require_tools()"     # exit 0, silent
ffmpeg -y -v error -f lavfi -i testsrc=d=5:s=320x240 -f lavfi -i sine=d=5 -shortest /tmp/s.mp4
printf '1\n00:00:01,000 --> 00:00:03,000\nhello\n' > /tmp/in.srt
python3 ffmpegsrt.py -i /tmp/s.mp4 --srt-in /tmp/in.srt -b -o /tmp/burn.mp4
CUDA_VISIBLE_DEVICES= python3 ffmpegsrt.py -i /tmp/s.mp4 --srt-in /tmp/in.srt -b -o /tmp/burn_cpu.mp4 --preset ultrafast
ffprobe -v error -show_entries stream=codec_name -of default=nw=1:nk=1 /tmp/burn.mp4
```

Pass: exit 0 throughout; ffprobe prints `hevc` and `aac`. With an NVIDIA GPU the first burn logs `on gpu (nvenc`; the second always logs `on cpu (x265` and `GPU not used:`. Needs ffmpeg built with libx265 and libass. `test_burn_in_uses_the_gpu_unless_it_cannot_encode` is the only test that runs the real `_run`.

## Known Gaps

- The first audio stream always wins; a commentary or dub track ordered first transcribes the wrong audio.
- Trim still encodes on the CPU.
- No flag forces the CPU. An empty `CUDA_VISIBLE_DEVICES` does, but it hides the GPU from Whisper as well.
- HEVC and 10-bit are hardcoded; no 8-bit or non-HEVC option for players that cannot decode it.
- No subprocess timeout.
- `AudioStream.language` is dead data.
