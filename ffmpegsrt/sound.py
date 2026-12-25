"""Non-speech sound events.

Whisper labels some of what it hears instead of transcribing it —
``[Music]``, ``(laughs)``, ``♪♪``, ``（笑）`` — and spells other sounds the way
they were made: ``Ouch!``, ``きゃあ``.  Left alone both are translated as if
they were dialogue, or, once the gameplan blanks them, dropped from the file
entirely.  This module recognises them so the pipeline can carry them through
as action tags: ``[cry]`` in the source, ``[哭泣]`` in the translation.

Nothing here invents a sound.  A cue becomes a tag only when the recogniser
already wrote one down.
"""

from __future__ import annotations

import re

from ffmpegsrt.srt import Cue

#: Bracket pairs a recogniser wraps a sound label in, including the full-width
#: forms that show up in CJK output.  ``*`` is its own opener and closer.
_WRAPPED_RE = re.compile(
    r"""^\s*
    (?: \[ \s*(?P<square>[^\[\]]+?)\s* \]
      | \( \s*(?P<round>[^()]+?)\s* \)
      | （ \s*(?P<wide>[^（）]+?)\s* ）
      | 【 \s*(?P<lenticular>[^【】]+?)\s* 】
      | \* \s*(?P<star>[^*]+?)\s* \*
    )
    \s*$""",
    re.VERBOSE,
)

#: Musical notes with no words among them, which is how Whisper and Japanese
#: captions write music: ``♪♪``, ``♪～``.  Notes around words are lyrics, and
#: lyrics are dialogue.
_NOTES_RE = re.compile(r"\W*[♪♫♬]\W*")

#: What a run of notes is called, having no label of its own.
_NOTES_LABEL = "music"

#: A cry, gasp or laugh spelled as it sounded, one word at a time.  Spellings
#: that double as a word stay out, whichever language it is a word in: ああ and
#: 嗯 (yes), いた (found it), "um" (Portuguese for one), "oo" (Tagalog for yes),
#: and 嘘, which is "shh" in Chinese but "no way!" in Japanese.
_CRY_RE = re.compile(
    r"""
    # English
      [grw]*a+h+ | a+r*g+h+ | a+w+ | e{2,}k+ | e+w+ | g+r{2,}
    | h+a+h* | h+e+h+ | h+o{2,} | (?:h+[aeio]+h*){2,} | h+m+ | m{2,}
    | o+h+ | o{2,}f+ | o+w+ | o+u+c+h+
    | p+h+e+w+ | p+s+t+ | s+h+ | u+r*g+h+ | u+h+
    | w+h+e+w+ | w+h+e{2,} | w+h*o+a+h* | w+h*o{2,}(?:h+o+)*
    # Japanese, with katakana folded to hiragana
    | あ[ぁーっ]* | ああ[あぁーっ]+ | い[ぃーっ]+ | う[うぅーっ]* | え+[ぇーっ]+
    | お[おぉーっ]* | う[うぅーっ]*[わお][あぁおぉーっ]* | うー+ん | ん[んーっ]*
    | は[あぁーっ]+ | ひ[いぃーっ]+ | ふ[うぅーっ]+ | へ[えぇーっ]+ | ほ[おぉーっ]+
    | わ[あぁーっ]+ | [きぎひ]ゃ[あぁーっ]* | く[ぅっ]+ | ぐ[うぅあぁわはーっ]+
    | し[ーっ]+ | ちっ+ | (?:痛|い[たて])[たてぇーっ]+
    | [あいうえお]?(?:[はひふへほ]っ?){2,}ー*
    # Chinese
    | [啊呀哎唉哟喲唷哦噢喔呃哇哈呵嘻哼咦咳呜嗚嘶嗷啧嘖]+
    # Korean
    | [아악앗]+ | 으+[악윽]* | 윽+ | 억 | 엇 | 헉+ | 흑+ | [하허호후히헤]{2,}
    | 꺄+악* | 꺅 | 우와+ | 쉿 | 음+ | 흠+ | 휴+ | 아야+ | 아이고
    """,
    re.VERBOSE,
)

#: Katakana sits a fixed distance above hiragana.  Cries come in either.
_TO_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}


def detect(text: str) -> str | None:
    """Return the sound label if *text* is entirely a marker or a cry.

    Only whole cues count.  A cue that mixes a sound with dialogue ("[Music] I
    can't wait", "Ouch, my foot") is speech that happens to mention a sound,
    and rewriting it would cost the line.

    Returns:
        The label with its wrapper or, for a cry, its punctuation removed, or
        ``None`` when the cue is ordinary dialogue.
    """
    match = _WRAPPED_RE.match(text)
    if match:
        label = next(value for value in match.groupdict().values() if value)
        return label.strip() or None

    if _NOTES_RE.fullmatch(text):
        return _NOTES_LABEL

    # "えっ?" and "Ha?" ask "what?", and a question is dialogue.
    if re.search(r"[?？]", text):
        return None

    words = re.findall(r"\w+", text.lower().translate(_TO_HIRAGANA))
    if words and all(_CRY_RE.fullmatch(word) for word in words):
        return re.sub(r"^\W+|\W+$", "", text)

    return None


def strip_brackets(text: str) -> str:
    """Unwrap a label the translator handed back still wrapped.

    The harness is asked to keep the brackets so it can see that a cue is a
    tag rather than a line of dialogue.  :meth:`Cue.display` adds them back on
    the way out, so they have to come off before the label is stored.
    """
    return detect(text) or text.strip()


def classify(cues: list[Cue]) -> int:
    """Mark every cue in *cues* that is a sound rather than dialogue.

    A marked cue keeps its label in ``text`` without the wrapper; the wrapper
    is reapplied by :meth:`Cue.display` so that every output mode brackets it
    the same way.

    Returns:
        How many cues were marked, for the caller's progress line.
    """
    found = 0
    for cue in cues:
        label = detect(cue.text)
        if label is None:
            continue
        cue.text = label
        cue.sound = True
        found += 1
    return found
