#!/usr/bin/env python3
"""Unit tests for the pure logic: no ffmpeg, no model, no API key.

Run either way::

    python3 test/test_units.py
    pytest test/test_units.py
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ffmpegsrt import (  # noqa: E402
    cli, config, langs, media, sound, srt, transcribe, translate,
)
from ffmpegsrt.srt import Cue  # noqa: E402


class TestTimestamps(unittest.TestCase):
    def test_format(self):
        self.assertEqual(srt.format_timestamp(0), "00:00:00,000")
        self.assertEqual(srt.format_timestamp(1.5), "00:00:01,500")
        self.assertEqual(srt.format_timestamp(3661.234), "01:01:01,234")

    def test_negative_clamps_to_zero(self):
        self.assertEqual(srt.format_timestamp(-5), "00:00:00,000")

    def test_parse_pads_short_millis(self):
        # "1" in the millis field means .100, not .001.
        self.assertAlmostEqual(srt.parse_timestamp("0", "00", "01", "1"), 1.1)
        self.assertAlmostEqual(srt.parse_timestamp("1", "02", "03", "004"), 3723.004)

    def test_round_trip(self):
        for seconds in (0.0, 0.001, 12.345, 3599.999, 7200.5):
            text = srt.format_timestamp(seconds)
            hours, minutes, rest = text.split(":")
            secs, millis = rest.split(",")
            self.assertAlmostEqual(
                srt.parse_timestamp(hours, minutes, secs, millis), seconds, places=3
            )


class TestSrtIO(unittest.TestCase):
    def _round_trip(self, cues, mode="source"):
        with tempfile.TemporaryDirectory() as tmp:
            path = srt.write_srt(cues, Path(tmp) / "out.srt", mode=mode)
            return path.read_text(encoding="utf-8"), srt.read_srt(path)

    def test_write_then_read(self):
        cues = [Cue(0.0, 1.5, "First line"), Cue(2.0, 3.25, "Second line")]
        _, parsed = self._round_trip(cues)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].text, "First line")
        self.assertAlmostEqual(parsed[1].end, 3.25, places=3)

    def test_empty_bodies_are_dropped_and_renumbered(self):
        cues = [Cue(0, 1, "kept"), Cue(1, 2, "   "), Cue(2, 3, "also kept")]
        text, parsed = self._round_trip(cues)
        self.assertEqual(len(parsed), 2)
        # Numbering must close over the hole, not skip 2.
        self.assertIn("1\n", text)
        self.assertIn("2\n", text)
        self.assertNotIn("3\n", text)

    def test_multi_line_body_survives(self):
        _, parsed = self._round_trip([Cue(0, 1, "top\nbottom")])
        self.assertEqual(parsed[0].text, "top\nbottom")

    def test_read_tolerates_missing_index_and_dot_millis(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "in.srt"
            path.write_text(
                "00:00:01.000 --> 00:00:02.000\nno index here\n", encoding="utf-8"
            )
            parsed = srt.read_srt(path)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].text, "no index here")

    def test_read_strips_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bom.srt"
            path.write_text(
                "\ufeff1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8"
            )
            self.assertEqual(srt.read_srt(path)[0].text, "hello")


class TestCueDisplay(unittest.TestCase):
    def test_source_mode_ignores_translation(self):
        cue = Cue(0, 1, "source", translated="translated")
        self.assertEqual(cue.display("source"), "source")

    def test_translated_and_bilingual(self):
        cue = Cue(0, 1, "source", translated="translated")
        self.assertEqual(cue.display("translated"), "translated")
        self.assertEqual(cue.display("bilingual"), "source\ntranslated")

    def test_untranslated_falls_back_to_source(self):
        cue = Cue(0, 1, "source")
        self.assertEqual(cue.display("translated"), "source")

    def test_sound_cue_is_bracketed_in_every_mode(self):
        cue = Cue(0, 1, "cry", translated="哭泣", sound=True)
        self.assertEqual(cue.display("source"), "[cry]")
        self.assertEqual(cue.display("translated"), "[哭泣]")
        self.assertEqual(cue.display("bilingual"), "[cry]\n[哭泣]")

    def test_untranslated_sound_cue_keeps_its_label(self):
        self.assertEqual(Cue(0, 1, "music", sound=True).display("translated"),
                         "[music]")


class TestShiftAndClip(unittest.TestCase):
    def test_shifts_onto_clip_timeline(self):
        cues = [Cue(100.0, 102.0, "a"), Cue(105.0, 107.0, "b")]
        shifted = srt.shift_and_clip(cues, start=100.0, duration=10.0)
        self.assertEqual(len(shifted), 2)
        self.assertAlmostEqual(shifted[0].start, 0.0)
        self.assertAlmostEqual(shifted[1].start, 5.0)

    def test_drops_cues_outside_the_window(self):
        cues = [Cue(0, 5, "before"), Cue(100, 102, "inside"), Cue(500, 502, "after")]
        shifted = srt.shift_and_clip(cues, start=99.0, duration=10.0)
        self.assertEqual([c.text for c in shifted], ["inside"])

    def test_straddling_cue_is_clamped_not_dropped(self):
        shifted = srt.shift_and_clip([Cue(8.0, 20.0, "long")], start=0.0, duration=10.0)
        self.assertEqual(len(shifted), 1)
        self.assertAlmostEqual(shifted[0].end, 10.0)

    def test_preserves_sound_flag_and_translation(self):
        cues = [Cue(10, 11, "cry", translated="哭泣", sound=True)]
        shifted = srt.shift_and_clip(cues, start=10.0)
        self.assertTrue(shifted[0].sound)
        self.assertEqual(shifted[0].translated, "哭泣")

    def test_no_args_is_a_copy(self):
        cues = [Cue(1, 2, "a")]
        self.assertEqual(len(srt.shift_and_clip(cues)), 1)


class TestSoundDetection(unittest.TestCase):
    def test_wrapped_markers(self):
        cases = {
            "[Music]": "Music",
            "(laughs)": "laughs",
            "[breathing]": "breathing",
            "(coughs)": "coughs",
            "*sobbing*": "sobbing",
            "（笑）": "笑",
            "【音楽】": "音楽",
            "  [ CRY ]  ": "CRY",
        }
        for text, expected in cases.items():
            self.assertEqual(sound.detect(text), expected, text)

    def test_musical_notes(self):
        self.assertEqual(sound.detect("♪♪"), "music")
        self.assertEqual(sound.detect("♪～"), "music")
        # Lyrics are words. As a tag the translator would cut them to one or two.
        self.assertIsNone(sound.detect("♪ I found in your eyes ♪"))

    def test_cries(self):
        cases = {
            "Ouch!": "Ouch",
            "AH": "AH",
            "Shhh...": "Shhh",
            "Ah! Whoa!": "Ah! Whoa",
            "きゃあ": "きゃあ",
            "キャーッ!": "キャーッ",
            "いてっ!": "いてっ",
            "哎哟!": "哎哟",
            "으악!": "으악",
        }
        for text, expected in cases.items():
            self.assertEqual(sound.detect(text), expected, text)

    def test_dialogue_is_not_a_sound(self):
        for text in (
            "Hello there",
            "I can hear her breathing",
            "[coughs] Are you okay?",
            "[Music] I cannot wait",
            "Ouch, my foot",
            # Spelled like a cry, used as a word: yes, yes, found it, no way.
            "Yeah!",
            "ああ",
            "いた!",
            "嘘!",
            # And as a question: what?
            "えっ?",
            "",
            "[]",
            "(He said)hi",
        ):
            self.assertIsNone(sound.detect(text), text)

    def test_classify_marks_and_counts(self):
        cues = [Cue(0, 1, "[Music]"), Cue(1, 2, "Hello"), Cue(2, 3, "(laughs)")]
        self.assertEqual(sound.classify(cues), 2)
        self.assertEqual([c.sound for c in cues], [True, False, True])
        # The wrapper is stripped; display() puts it back.
        self.assertEqual(cues[0].text, "Music")
        self.assertEqual(cues[0].display("source"), "[Music]")
        self.assertEqual(cues[1].text, "Hello")

    def test_strip_brackets_unwraps_a_returned_label(self):
        self.assertEqual(sound.strip_brackets("[哭泣]"), "哭泣")
        self.assertEqual(sound.strip_brackets("哭泣"), "哭泣")
        self.assertEqual(sound.strip_brackets("  哭泣  "), "哭泣")

    def test_tagged_cue_survives_an_srt_round_trip(self):
        cues = [Cue(0, 1, "[Music]"), Cue(1, 2, "Hello")]
        sound.classify(cues)
        with tempfile.TemporaryDirectory() as tmp:
            path = srt.write_srt(cues, Path(tmp) / "o.srt", mode="source")
            reparsed = srt.read_srt(path)
        self.assertEqual(reparsed[0].text, "[Music]")
        # Re-classifying restores the flag on the automatic --srt-in path.
        self.assertEqual(sound.classify(reparsed), 1)
        self.assertTrue(reparsed[0].sound)


class TestParser(unittest.TestCase):
    def test_sound_tags_option_is_removed(self):
        parser = cli.build_parser()
        help_text = parser.format_help()
        self.assertNotIn("--sound-tags", help_text)
        self.assertIn("--no-vad", help_text)

        with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as caught:
            parser.parse_args(["-i", "movie.mp4", "--sound-tags"])
        self.assertEqual(caught.exception.code, 2)

    def test_vad_is_opt_in(self):
        parse = cli.build_parser().parse_args
        self.assertFalse(parse(["-i", "movie.mp4"]).vad)
        self.assertTrue(parse(["-i", "movie.mp4", "--vad"]).vad)
        # Written into commands from when the filter was on by default.
        self.assertFalse(parse(["-i", "movie.mp4", "--no-vad"]).vad)


class TestGetCues(unittest.TestCase):
    def test_existing_srt_classifies_sound_markers_automatically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = srt.write_srt(
                [
                    Cue(0, 1, "[breathing]"),
                    Cue(1, 2, "Are you okay?"),
                    Cue(2, 3, "(coughs)"),
                ],
                root / "input.srt",
                mode="source",
            )
            args = cli.build_parser().parse_args(
                [
                    "-i", "movie.mp4", "--srt-in", str(path),
                    "-s", str(root / "out.srt"),
                ]
            )
            with mock.patch.object(cli, "_log"):
                cues = cli._get_cues(args, Path("unused.mp4"), root, None)

        self.assertEqual([cue.sound for cue in cues], [True, False, True])
        self.assertEqual([cue.text for cue in cues],
                         ["breathing", "Are you okay?", "coughs"])

    def test_transcription_classifies_sound_markers_automatically(self):
        args = cli.build_parser().parse_args(
            ["-i", "movie.mp4", "-s", "out.srt"]
        )
        result = cli.transcribe.Transcript(
            cues=[
                Cue(0, 1, "(coughs)"),
                Cue(1, 2, "I am coughing"),
                Cue(2, 3, "[breathing]"),
            ],
            language="en",
            language_probability=0.99,
            duration=3.0,
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(
                cli.media, "extract_audio", return_value=Path("audio.wav")
            ),
            mock.patch.object(
                cli.transcribe, "transcribe", return_value=result
            ) as transcribe,
            mock.patch.object(cli, "_log"),
        ):
            cues = cli._get_cues(args, Path("movie.mp4"), Path(tmp), None)

        self.assertEqual([cue.sound for cue in cues], [True, False, True])
        self.assertEqual([cue.text for cue in cues],
                         ["coughs", "I am coughing", "breathing"])
        # The filter would remove the very sounds this test classifies.
        self.assertFalse(transcribe.call_args.kwargs["vad_filter"])


class TestTranscribe(unittest.TestCase):
    """transcribe() over a stand-in for faster-whisper, which is not needed."""

    #: Stands in for the symbols faster-whisper bans by default.
    BANNED = ["(", " [", "))", "♪♪", " -(", "#"]

    def _transcribe(self, *segments, duration=600.0):
        """Transcribe audio in which the model hears exactly *segments*.

        Each segment is a list of ``(start, end, word)``, or a tuple of that
        list, its no-speech probability and its log-probability.
        """
        def segment(spec):
            words, no_speech, logprob = (
                spec if isinstance(spec, tuple) else (spec, 0.1, -0.3)
            )
            return SimpleNamespace(
                # Whisper's own idea of the segment: the whole of the audio.
                start=0.0, end=duration, text="".join(w[2] for w in words),
                words=[SimpleNamespace(start=a, end=b, word=w) for a, b, w in words],
                no_speech_prob=no_speech, avg_logprob=logprob,
            )

        self.model = mock.Mock()
        self.model.transcribe.return_value = (
            iter([segment(spec) for spec in segments]),
            SimpleNamespace(
                language="en", language_probability=1.0, duration=duration
            ),
        )
        tokenizer = SimpleNamespace(
            non_speech_tokens=tuple(range(len(self.BANNED))),
            decode=lambda tokens: "".join(self.BANNED[t] for t in tokens),
        )
        fake = SimpleNamespace(
            WhisperModel=lambda *args, **kwargs: self.model,
            Tokenizer=lambda *args, **kwargs: tokenizer,
        )
        with mock.patch.dict(
            sys.modules, {"faster_whisper": fake, "faster_whisper.tokenizer": fake}
        ):
            return transcribe.transcribe("audio.wav").cues

    def test_cue_leaves_the_screen_when_the_talking_stops(self):
        # Regression: cues took the segment's times, so "I have failed", spoken
        # at 445s, was on screen from 229s to 446s.
        cue, = self._transcribe(
            [(445.2, 445.4, " I"), (445.4, 445.6, " have"), (445.6, 446.4, " failed.")]
        )
        self.assertEqual(cue.text, "I have failed.")
        self.assertAlmostEqual(cue.start, 445.2)
        self.assertAlmostEqual(cue.end, 446.9)
        self.assertTrue(self.model.transcribe.call_args.kwargs["word_timestamps"])

    def test_segment_is_cut_at_a_silence(self):
        cues = self._transcribe(
            [(10.0, 11.5, " Sit"), (11.9, 12.5, " still."), (30.0, 31.5, " Goodnight.")]
        )
        self.assertEqual([c.text for c in cues], ["Sit still.", "Goodnight."])
        self.assertAlmostEqual(cues[0].end, 13.0)
        self.assertAlmostEqual(cues[1].start, 30.0)

    def test_short_cue_is_held_but_never_into_the_next(self):
        cues = self._transcribe([(5.0, 5.2, " Go!")], [(8.0, 8.2, " Run!")],
                                [(8.6, 9.8, " This way!")])
        self.assertEqual([(c.start, round(c.end, 2)) for c in cues],
                         [(5.0, 6.0), (8.0, 8.6), (8.6, 10.3)])

    def test_cue_that_would_only_flicker_makes_the_next_one_wait(self):
        cues = self._transcribe([(5.0, 5.1, " [laughs]")], [(5.1, 7.0, " Goodnight.")])
        self.assertEqual([(c.start, c.end) for c in cues], [(5.0, 5.5), (5.5, 7.5)])
        # Not when the film would be over before the next one's turn.
        cues = self._transcribe([(9.6, 9.7, " [laughs]")], [(9.8, 9.9, " Bye.")],
                                duration=10.0)
        self.assertEqual([(c.start, c.end) for c in cues], [(9.6, 9.8), (9.8, 10.0)])

    def test_sound_repeated_back_to_back_is_one_cue(self):
        cues = self._transcribe([(1.0, 2.0, " [gasps]")], [(2.0, 3.0, " (gasps)")],
                                [(20.0, 21.5, " [gasps]")])
        self.assertEqual([(c.start, c.end) for c in cues], [(1.0, 3.5), (20.0, 22.0)])

    def test_line_made_up_over_music_is_dropped(self):
        cues = self._transcribe(
            ([(1.0, 2.0, " Thank"), (2.0, 3.0, " you.")], 0.93, -0.72),
            # The same scores are what a real sound looks like.
            ([(5.0, 6.0, " [screams]")], 0.93, -0.72),
            # A quiet line Whisper is sure of.
            ([(9.0, 10.0, " 私だけが")], 0.93, -0.31),
        )
        self.assertEqual([c.text for c in cues], ["[screams]", "私だけが"])
        # Most of them never get that far: the decoder skips quiet it doubts.
        options = self.model.transcribe.call_args.kwargs
        self.assertGreater(options["hallucination_silence_threshold"], 0)

    def test_silence_marker_is_not_a_cue(self):
        cues = self._transcribe(
            [(1.0, 2.0, " [BLANK_AUDIO]")], [(5.0, 6.0, " [BLANK AUDIO]")],
            [(9.0, 10.0, " (silence)")], [(13.0, 14.0, " Silence!")],
        )
        self.assertEqual([c.text for c in cues], ["Silence!"])

    def test_only_sound_markers_are_unbanned(self):
        # Regression: with brackets banned Whisper cannot write "[gasps]", so
        # no transcription ever produced a sound tag.
        self._transcribe([(1.0, 2.0, " Hi.")])
        options = self.model.transcribe.call_args.kwargs
        self.assertEqual([self.BANNED[t] for t in options["suppress_tokens"]],
                         [" -(", "#"])
        self.assertFalse(options["vad_filter"])

    @unittest.skipUnless(
        importlib.util.find_spec("faster_whisper"), "faster-whisper is not installed"
    )
    def test_installed_faster_whisper_reads_the_audio(self):
        # Regression: PyAV 19 dropped an argument faster-whisper 1.2.1 passes,
        # so a fresh install loaded the model and then died opening the file.
        from faster_whisper import decode_audio

        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audio.wav")
            with wave.open(path, "wb") as wav:   # the format extract_audio writes
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(bytes(2 * 16000))
            self.assertEqual(len(decode_audio(path)), 16000)


class TestLanguages(unittest.TestCase):
    def test_bare_zh_is_simplified(self):
        # Regression: both Chinese entries register the code "zh", and the
        # later one used to win, silently making `-t zh` mean Traditional.
        self.assertEqual(langs.resolve("zh").name, "Simplified Chinese")

    def test_chinese_variants(self):
        self.assertEqual(langs.resolve("zh_cn").name, "Simplified Chinese")
        self.assertEqual(langs.resolve("zh-tw").name, "Traditional Chinese")
        self.assertEqual(langs.resolve("cht").name, "Traditional Chinese")

    def test_aliases_and_case(self):
        self.assertEqual(langs.resolve("JP").code, "ja")
        self.assertEqual(langs.resolve("  Korean ").code, "ko")

    def test_unknown_short_code_passes_through(self):
        # Whisper's language list is longer than the table; do not block it.
        self.assertEqual(langs.resolve("sv").code, "sv")

    def test_nonsense_is_rejected(self):
        with self.assertRaises(ValueError):
            langs.resolve("klingon!!")


class TestConfig(unittest.TestCase):
    def setUp(self):
        # Credential resolution reads the environment and both the working
        # directory and the checkout root, and this checkout has a real .env.
        # Cut every one of those off so the tests measure the code, not the
        # machine they run on.
        empty = Path(tempfile.mkdtemp(prefix="ffmpegsrt-test-"))
        patches = [
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(config, "PROJECT_ROOT", empty),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(empty.rmdir)
        self.empty = empty

    def test_redact(self):
        self.assertEqual(config.redact(None), "<unset>")
        self.assertEqual(config.redact("short"), "***")
        self.assertEqual(config.redact("sk-abcdefghij"), "sk-***ij")

    def test_dotenv_parsing_and_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "# comment\n\nFFMPEGSRT_MODEL='from-env'\nBARE\n", encoding="utf-8"
            )
            (root / ".env.local").write_text(
                'FFMPEGSRT_MODEL="from-local"\n', encoding="utf-8"
            )
            values = config.load_dotenv(root)
        self.assertEqual(values["FFMPEGSRT_MODEL"], "from-local")
        self.assertNotIn("BARE", values)

    def test_explicit_args_win_and_are_stripped(self):
        resolved = config.resolve_llm_config(
            " https://x/v1 ", " key ", " model ", project_root=self.empty
        )
        self.assertEqual(resolved.api_base, "https://x/v1")
        self.assertEqual(resolved.model, "model")

    def test_checkout_root_is_consulted_when_cwd_has_no_env(self):
        # Running from wherever the movie lives must still find the .env that
        # sits next to .env.example in the checkout.
        (self.empty / ".env").write_text(
            "FFMPEGSRT_API_BASE=https://root/v1\n"
            "FFMPEGSRT_API_KEY=k\nFFMPEGSRT_MODEL=m\n",
            encoding="utf-8",
        )
        self.addCleanup((self.empty / ".env").unlink)
        with tempfile.TemporaryDirectory() as elsewhere:
            resolved = config.resolve_llm_config(project_root=Path(elsewhere))
        self.assertEqual(resolved.api_base, "https://root/v1")

    def test_repr_does_not_leak_the_key(self):
        cfg = config.LLMConfig("https://x/v1", "sk-supersecretvalue", "m")
        self.assertNotIn("supersecret", repr(cfg))

    def test_missing_values_name_the_flag_and_the_env_var(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.resolve_llm_config("https://x/v1", "", "m",
                                      project_root=self.empty)
        message = str(caught.exception)
        self.assertIn("--api-key", message)
        self.assertIn("FFMPEGSRT_API_KEY", message)


class TestCoerceLines(unittest.TestCase):
    def test_plain_list(self):
        self.assertEqual(translate._coerce_lines(["a", "b"], 2), ["a", "b"])

    def test_wrong_length_is_rejected(self):
        # A short list would desync every following subtitle, so it must not
        # be padded or accepted.
        self.assertIsNone(translate._coerce_lines(["a"], 2))
        self.assertIsNone(translate._coerce_lines(["a", "b", "c"], 2))

    def test_non_list_is_rejected(self):
        self.assertIsNone(translate._coerce_lines("a\nb", 2))
        self.assertIsNone(translate._coerce_lines(None, 2))

    def test_self_numbered_output_is_stripped(self):
        self.assertEqual(translate._coerce_lines(["1. one", "2) two"], 2),
                         ["one", "two"])

    def test_dict_shapes(self):
        raw = [{"text": "one"}, {"translation": "two"}, {"3": "three"}]
        self.assertEqual(translate._coerce_lines(raw, 3), ["one", "two", "three"])

    def test_numbered_renders_sound_cues_bracketed(self):
        cues = [
            Cue(0, 1, "I am coughing"),
            Cue(1, 2, "coughs", sound=True),
            Cue(2, 3, "breathing", sound=True),
        ]
        self.assertEqual(
            translate._numbered(cues),
            "1. I am coughing\n2. [coughs]\n3. [breathing]",
        )


class TestMediaHelpers(unittest.TestCase):
    def test_escape_filter_path(self):
        escaped = media.escape_filter_path(r"C:\clips\a'b.srt")
        self.assertNotIn(":", escaped.replace(r"\:", ""))
        self.assertIn(r"\\", escaped)
        self.assertIn(r"\'", escaped)

    def test_force_style_carries_font_and_size(self):
        style = media.build_force_style("My Font", 33)
        self.assertIn("FontName=My Font", style)
        self.assertIn("FontSize=33", style)
        self.assertIn("Alignment=2", style)

    def test_default_compute_type(self):
        self.assertEqual(transcribe.default_compute_type("cpu"), "int8")
        self.assertEqual(transcribe.default_compute_type("cuda"), "float16")

    def _capture_ffmpeg(self, call):
        """Run *call* with ``media._run`` stubbed, returning the ffmpeg argv."""
        seen = []

        def fake_run(cmd, what):
            seen.append(cmd)
            Path(cmd[-1]).write_bytes(b"x")   # the callers check the output exists

        with mock.patch.object(media, "_run", fake_run):
            call()
        return seen[0]

    def test_video_is_encoded_as_10_bit_hevc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "in.srt").write_text("")
            commands = {
                "trim": self._capture_ffmpeg(
                    lambda: media.trim(tmp / "in.mp4", tmp / "clip.mp4", duration=1)
                ),
                "burn_in": self._capture_ffmpeg(
                    lambda: media.burn_in(
                        tmp / "in.mp4", tmp / "in.srt", tmp / "out.mp4"
                    )
                ),
                "burn_in on the gpu": self._capture_ffmpeg(
                    lambda: media.burn_in(
                        tmp / "in.mp4", tmp / "in.srt", tmp / "out.mp4", gpu=True
                    )
                ),
            }

        for what, cmd in commands.items():
            encoder, pix_fmt = (
                ("hevc_nvenc", "p010le") if "gpu" in what
                else ("libx265", "yuv420p10le")
            )
            with self.subTest(what):
                self.assertNotIn("libx264", cmd)
                self.assertEqual(cmd[cmd.index("-c:v") + 1], encoder)
                self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], pix_fmt)
                self.assertEqual(cmd[cmd.index("-tag:v") + 1], "hvc1")

    def test_burn_in_uses_the_gpu_unless_it_cannot_encode(self):
        # ffmpeg 7.1 on a machine without the driver, given a damaged film.
        no_driver = (
            "[h264 @ 0x5bdb877a1900] Error splitting the input into NAL units.\n"
            "[hevc_nvenc @ 0x5b329094e800] Cannot load libcuda.so.1\n"
            "[vost#0:0/hevc_nvenc @ 0x5b3290955b80] Error while opening encoder\n"
        )
        movie = media.MediaInfo(
            Path("movie.mp4"), 1.0, True, media.AudioStream(1, "aac", 2, 48000)
        )
        for stderr, encoder, quality, note in (
            ("", "hevc_nvenc", "-qp", "note: --preset only applies to x265"),
            (no_driver, "libx265", "-crf", "GPU not used: Cannot load libcuda.so.1"),
        ):
            with self.subTest(encoder), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out.mp4"
                cues = srt.write_srt([Cue(0, 1, "hello")], Path(tmp) / "in.srt")
                commands = []

                def fake_run(cmd, **_):
                    commands.append(cmd)
                    if cmd[-1] == str(out):
                        out.write_bytes(b"x")
                        return SimpleNamespace(returncode=0, stderr="")
                    return SimpleNamespace(returncode=bool(stderr), stderr=stderr)

                with (
                    mock.patch.object(media.subprocess, "run", fake_run),
                    mock.patch.object(media, "require_tools"),
                    mock.patch.object(media, "probe", return_value=movie),
                    mock.patch.object(cli, "_log") as log,
                ):
                    code = cli.main([
                        "-i", "movie.mp4", "--srt-in", str(cues),
                        "-b", "-o", str(out), "--crf", "23", "--preset", "slow",
                    ])

                self.assertEqual(code, 0)
                check, burn = commands
                self.assertIn("hevc_nvenc", check)
                # A damaged opening is not the GPU's fault, and NVENC gives
                # some of its reasons only as warnings.
                self.assertEqual(check[check.index("-max_error_rate") + 1], "1")
                self.assertEqual(check[check.index("-v") + 1], "warning")

                self.assertEqual(burn[burn.index("-c:v") + 1], encoder)
                self.assertEqual(burn[burn.index(quality) + 1], "23")
                # NVENC has a "slow" of its own, so it would not complain.
                self.assertEqual("slow" in burn, encoder == "libx265")
                self.assertIn(" " * 11 + note, [c.args[0] for c in log.mock_calls])


class TestKernessCheck(unittest.TestCase):
    def test_stale_build_is_reported_before_any_work(self):
        # pip installs a copy, so bumping the submodule leaves the old build
        # behind. This one predates Session.add_agent.
        stale = SimpleNamespace(
            Session=object,
            __file__="/env/kerness/__init__.py",
            __spec__=mock.sentinel.spec,
        )
        argv = [
            "-i", "movie.mp4", "-t", "zh_cn", "-s", "out.srt",
            "--api-base", "https://x/v1", "--api-key", "k", "--llm-model", "m",
        ]
        with (
            mock.patch.dict(sys.modules, {"kerness": stale}),
            mock.patch.object(cli.media, "require_tools"),
            mock.patch.object(
                cli.media, "probe", side_effect=media.MediaError("got to the movie")
            ) as probe,
            mock.patch.object(cli, "_log") as log,
        ):
            code = cli.main(argv)

        probe.assert_not_called()
        self.assertEqual(code, 1)
        message = log.call_args.args[0]
        self.assertIn("/env/kerness", message)
        self.assertIn("pip install ./vendor/kerness/bindings/python", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
