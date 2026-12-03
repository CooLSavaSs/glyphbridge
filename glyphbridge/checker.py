"""Meaning checker ("çeviri denetçisi").

It does not translate. It embeds the source sentence and the translation with a
multilingual sentence encoder (LaBSE, 109 languages) and compares their meaning.
If the similarity is below the threshold the router sends the sentence to the next
backend; if no backend passes, the best attempt is returned with ``flagged=True``
so the user can see it next to the original.

Sentence similarity alone misses errors that keep the overall meaning close: a wrong
number, a dropped or changed name. So the checker also runs two cheap, model-free
consistency checks (``consistency``):

* every number in the source must appear in the translation;
* names (capitalised words inside a Latin-script sentence) must survive when both
  sides use the Latin script.
"""

from __future__ import annotations

import os
import re
import unicodedata
from functools import lru_cache
from typing import List, Optional, Sequence

MODEL_ID = os.environ.get("GLYPHBRIDGE_CHECKER_MODEL", "sentence-transformers/LaBSE")
THRESHOLD = float(os.environ.get("GLYPHBRIDGE_CHECK_THRESHOLD", "0.75"))


@lru_cache(maxsize=1)
def _encoder():
    if os.environ.get("GLYPHBRIDGE_DISABLE_CHECKER") == "1":
        return None
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
        from .cards import CARDS
        revision = CARDS["checker"].revision if MODEL_ID == CARDS["checker"].repo else None
        return SentenceTransformer(MODEL_ID, device="cpu", revision=revision)
    except Exception:
        return None


class Checker:
    def __init__(self, threshold: float = THRESHOLD):
        self.threshold = threshold

    @property
    def available(self) -> bool:
        return _encoder() is not None

    def similarity(self, sources: Sequence[str], translations: Sequence[str]) -> List[Optional[float]]:
        enc = _encoder()
        if enc is None:
            return [None] * len(sources)
        a = enc.encode(list(sources), normalize_embeddings=True)
        b = enc.encode(list(translations), normalize_embeddings=True)
        return [round(float((x * y).sum()), 4) for x, y in zip(a, b)]

    def passes(self, score: Optional[float]) -> bool:
        return score is None or score >= self.threshold


# -- model-free consistency checks ---------------------------------------------
_NUM = re.compile(r"\d+(?:[.,\u00a0 ]\d{3})*(?:[.,]\d+)?")
_WORD = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)


_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")


def _numbers(text: str) -> List[str]:
    # Clock times compare on a 12-hour dial: 14:30 and 2:30 p.m. are the same time.
    out = [f"{int(h) % 12}:{mm}" for h, mm in _TIME.findall(text)]
    text = _TIME.sub(" ", text)
    for m in _NUM.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if digits:
            out.append(digits.lstrip("0") or "0")
    return out


def _is_latin(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum("LATIN" in unicodedata.name(c, "") for c in letters) / len(letters) > 0.8


def _names(text: str) -> List[str]:
    """Capitalised words that are not the first word of a sentence."""
    names, start = [], True
    for m in _WORD.finditer(text):
        word = m.group()
        before = text[:m.start()].rstrip()
        start = not before or before[-1] in ".!?:;\"“«("
        if not start and word[0].isupper() and len(word) >= 3:
            names.append(re.split(r"['’]", word)[0])   # Ahmet'in -> Ahmet
    return names


NOUN_CAPS = {"de", "lb"}  # languages that capitalise every noun (German, Luxembourgish)


def consistency(source: str, translation: str, source_lang: Optional[str] = None) -> List[str]:
    """Problems that sentence similarity cannot see. Empty list = no problem found.

    The name check is skipped for languages that capitalise every noun: there a capital
    letter does not mark a name (golden-v2: 14 of 15 German sentences were false alarms).
    """
    problems = []
    # A broken card can return only punctuation ("." for every Korean sentence, CI #102).
    if sum(c.isalpha() for c in source) >= 3 and not any(c.isalpha() for c in translation):
        return ["empty translation"]
    have = _numbers(translation)
    for n in _numbers(source):
        if n in have:
            have.remove(n)
        else:
            problems.append(f"number {n} missing")
    rep = _repeated(source, translation)
    if rep:
        problems.append(f"repeated text: {rep}")
    if source_lang not in NOUN_CAPS and _is_latin(source) and _is_latin(translation):
        words = [_fold(w) for w in _WORD.findall(translation)]
        for name in _names(source):
            if _fold(name) in _NOT_NAMES:
                continue
            # A short folded prefix allows suffixes and exonyms (Türkiye/Turkey, Londra/London,
            # İstanbul/Istanbul) while still catching a name that was dropped or replaced.
            prefix = _fold(name)[:4]
            if not any(w.startswith(prefix) for w in words):
                problems.append(f"name {name} missing")
    return problems


# Capitalised words that are not names: weekdays and months (English, Turkish, German,
# French, Spanish), which some languages capitalise and others do not, or translate.
_NOT_NAMES = set("""
monday tuesday wednesday thursday friday saturday sunday january february march april may june
july august september october november december
pazartesi sali carsamba persembe cuma cumartesi pazar ocak subat mart nisan mayis haziran temmuz
agustos eylul ekim kasim aralik
montag dienstag mittwoch donnerstag freitag samstag sonntag januar februar marz juni juli oktober
dezember
""".split())


# Sentence ends in many scripts: Latin, Amharic (።), CJK (。！？), Arabic (؟), Devanagari (।).
_SENT_END = r"(?<=[.!?\u1362\u3002\uff01\uff1f\u061f\u0964])\s*"
_LOOP_ITEM = re.compile(r"([^\s,،、;.!?]+(?:\s+[^\s,،、;.!?]+){0,2})(?:\s*[,،、]\s*\1){2,}", re.IGNORECASE)


def _norm(part: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", part.lower()).split())


def _sentences(text: str) -> List[str]:
    return [p for p in re.split(_SENT_END, text) if p.strip()]


def _repeated(source: str, translation: str) -> str:
    """A sentence the model wrote twice although the source has it once."""
    parts = [_norm(p) for p in _sentences(translation)]
    src = _norm(source)
    for i, p in enumerate(parts):
        if len(p.split()) >= 2 and p in parts[i + 1:] and src.count(p) < 2:
            return p
    return ""


def drop_repeats(source: str, translation: str) -> str:
    """Undo a decoding loop: drop a sentence the model wrote again although the source
    has it only once, and collapse "word, word, word, ..." runs the source does not have.
    Text the source itself repeats is kept."""
    # The source is in another language, so compare the source with itself: if it repeats
    # a sentence or a "word, word, word" run on purpose, the translation may too.
    src_parts = [_norm(p) for p in _sentences(source)]
    if len(set(src_parts)) < len(src_parts) or any(
            a.endswith(" " + b) for a, b in zip(src_parts, src_parts[1:]) if b):
        return translation
    if not _LOOP_ITEM.search(source):
        translation = _LOOP_ITEM.sub(r"\1", translation)
    out, seen, prev = [], set(), ""
    for part in _sentences(translation):
        key = _norm(part)
        # Two words, or a non-Latin sentence without spaces (Chinese, Japanese).
        long_enough = len(key.split()) >= 2 or (len(key) >= 2 and not key.isascii())
        again = key in seen or (prev.endswith(" " + key) and len(key.split()) >= 2)
        if key and again and long_enough:
            continue
        seen.add(key)
        prev = key
        out.append(part.strip())
    sep = "" if any(c in translation for c in "\u3002\uff01\uff1f") else " "
    return sep.join(out) if out else translation


def _fold(word: str) -> str:
    """Lower-case without accents: İstanbul -> istanbul, Türkiye -> turkiye."""
    word = word.replace("İ", "I").replace("ı", "i").lower()
    return "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))
