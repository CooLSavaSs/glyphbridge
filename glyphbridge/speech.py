"""Speech translation (v0.3 preview): speech -> text -> translation -> speech.

* Speech-to-text: OpenAI Whisper (MIT) through Transformers, the ``whisper`` card.
  Reading audio files needs the ``ffmpeg`` program.
* Text-to-speech: the ``espeak-ng`` program (100+ languages, fully offline).
  Natural-sounding Piper voices are planned as cards.
* Live mode: ``glyphbridge listen`` records the microphone in short chunks
  (``sounddevice``) and prints each chunk's transcript and translation.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from typing import List, Optional, Tuple

from .cards import CARDS
from .engine import TranslationResult, get_engine

AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".opus", ".webm"}


@lru_cache(maxsize=1)
def _asr():
    try:
        from transformers import pipeline  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Speech needs: pip install glyphbridge (transformers) and ffmpeg") from exc
    card = CARDS["whisper"]
    return pipeline("automatic-speech-recognition", model=card.repo, revision=card.revision, device="cpu")


def transcribe(path: str, source: str = "auto") -> str:
    """Return the text spoken in an audio file."""
    kwargs = {"return_timestamps": True}
    if source not in (None, "", "auto"):
        kwargs["generate_kwargs"] = {"language": source, "task": "transcribe"}
    result = _asr()(path, **kwargs)
    return result["text"].strip()


def _windows_voice(lang: str) -> Optional[str]:
    """Name of an installed Windows (SAPI) voice for ``lang``, if any."""
    if os.name != "nt":
        return None
    ps = ("Add-Type -AssemblyName System.Speech; "
          "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | "
          "% { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.TwoLetterISOLanguageName }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        name, _, code = line.strip().rpartition("|")
        if name and code.lower() == lang.lower().split("-")[0]:
            return name
    return None


def _espeak() -> Optional[str]:
    """espeak-ng on PATH, or where its Windows installer puts it (not added to PATH)."""
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if exe or os.name != "nt":
        return exe
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        path = os.path.join(root or "", "eSpeak NG", "espeak-ng.exe")
        if root and os.path.isfile(path):
            return path
    return None


VOICES_DIR = os.environ.get("GLYPHBRIDGE_VOICES",
                            os.path.join(os.path.expanduser("~"), ".cache", "glyphbridge", "voices"))


def piper_voice(lang: str) -> Optional[str]:
    """A downloaded Piper voice (``<lang>_<REGION>-<name>-<quality>.onnx``) for ``lang``."""
    code = lang.lower().split("-")[0].split("_")[0]
    try:
        names = sorted(os.listdir(VOICES_DIR))
    except OSError:
        return None
    rank = {"high": 0, "medium": 1, "low": 2, "x_low": 3}
    found = [n for n in names if n.endswith(".onnx") and n.split("_")[0].lower() == code
             and os.path.isfile(os.path.join(VOICES_DIR, n + ".json"))]
    found.sort(key=lambda n: rank.get(n[:-5].rsplit("-", 1)[-1], 9))
    return os.path.join(VOICES_DIR, found[0]) if found else None


MMS_SCRIPTS = ("", "-script_latin", "-script_arabic", "-script_cyrillic", "-script_devanagari")


def iso3_codes(lang: str) -> List[str]:
    """ISO 639-3 codes for a language code: 'tr' -> ['tur'], 'ar' -> ['arb', 'ara'], 'quz' -> ['quz']."""
    from .lid import ISO3_TO_1
    code = lang.lower().split("-")[0].split("_")[0]
    found = [k for k, v in ISO3_TO_1.items() if v == code]
    return found + [code] if len(code) == 3 and code not in found else found or [code]


def _mms_repo_cached(lang: str) -> Optional[str]:
    """The installed Meta MMS-TTS model for ``lang`` (facebook/mms-tts-<iso3>[-script_x])."""
    try:
        from huggingface_hub import scan_cache_dir  # type: ignore
        have = {r.repo_id for r in scan_cache_dir().repos}
    except Exception:  # noqa: BLE001 - no cache yet
        return None
    for c in iso3_codes(lang):
        for sfx in MMS_SCRIPTS:
            if f"facebook/mms-tts-{c}{sfx}" in have:
                return f"facebook/mms-tts-{c}{sfx}"
    return None


_MMS = {}


def _mms_speak(repo: str, text: str, out_wav: str) -> str:
    """Meta MMS-TTS (VITS, 1,100+ languages, CC-BY-NC-4.0 weights) through Transformers."""
    import wave
    import numpy as np  # type: ignore
    import torch  # type: ignore
    from transformers import AutoTokenizer, VitsModel  # type: ignore
    if repo not in _MMS:
        _MMS[repo] = (AutoTokenizer.from_pretrained(repo), VitsModel.from_pretrained(repo))
    tok, model = _MMS[repo]
    if getattr(tok, "is_uroman", False):
        try:
            import uroman  # type: ignore
        except ImportError as exc:
            raise RuntimeError(f"{repo} reads Latin letters only: pip install uroman") from exc
        text = uroman.Uroman().romanize_string(text)
    with torch.no_grad():
        audio = model(**tok(text, return_tensors="pt")).waveform[0].numpy()
    pcm = (np.clip(audio, -1, 1) * 32767).astype("int16")
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(model.config.sampling_rate)
        wf.writeframes(pcm.tobytes())
    return out_wav


def _piper_available() -> bool:
    import importlib.util
    return importlib.util.find_spec("piper") is not None


def speak(text: str, lang: str, out_wav: str) -> str:
    """Write ``text`` as speech in language ``lang`` to ``out_wav``, with the most natural
    voice installed: a Piper voice (most natural, ~60 languages), else a Meta MMS voice
    (1,100+ languages), else a Windows voice, else espeak-ng (robotic, 100+ languages).
    ``glyphbridge voices install <lang>`` fetches the best one there is."""
    model = piper_voice(lang) if _piper_available() else None
    if model:
        # Piper is GPL-3.0: run it as its own program, never import it into Glyphbridge.
        import sys
        subprocess.run([sys.executable, "-m", "piper", "-m", model, "-f", out_wav], input=text.encode("utf-8"),
                       check=True, capture_output=True)
        return out_wav
    repo = _mms_repo_cached(lang)
    if repo:
        return _mms_speak(repo, text, out_wav)
    voice = _windows_voice(lang)
    if voice:
        # Text, voice and path go in through environment variables, never into the command text.
        ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.SelectVoice($env:GB_VOICE); $s.SetOutputToWaveFile($env:GB_OUT); $s.Speak($env:GB_TEXT); "
              "$s.Dispose()")
        env = dict(os.environ, GB_VOICE=voice, GB_OUT=out_wav, GB_TEXT=text)
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True, capture_output=True)
        return out_wav
    exe = _espeak()
    if exe:
        subprocess.run([exe, "-v", lang, "-w", out_wav, text], check=True, capture_output=True)
        return out_wav
    raise RuntimeError(f"no voice for '{lang}'. For a natural voice: pip install piper-tts, then "
                       f"glyphbridge voices install {lang}")


PIPER_VOICES_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def voice_catalog() -> dict:
    """Piper's voice list (name -> info) from the official rhasspy/piper-voices repo."""
    import json
    import urllib.request
    with urllib.request.urlopen(PIPER_VOICES_URL + "voices.json", timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def install_mms_voice(lang: str) -> str:
    """Download Meta's MMS-TTS model for ``lang`` (about 145 MB; 1,100+ languages)."""
    from huggingface_hub import snapshot_download  # type: ignore
    from huggingface_hub.utils import RepositoryNotFoundError  # type: ignore
    for c in iso3_codes(lang):
        for sfx in MMS_SCRIPTS:
            repo = f"facebook/mms-tts-{c}{sfx}"
            try:
                snapshot_download(repo, allow_patterns=["*.json", "*.safetensors", "*.txt"])
                return repo + " (MMS, CC-BY-NC-4.0)"
            except RepositoryNotFoundError:
                continue
            except Exception as exc:  # noqa: BLE001 - gated / network: try the next name
                if "404" in str(exc) or "401" in str(exc):
                    continue
                raise
    raise RuntimeError(f"no voice for '{lang}' in Piper or MMS; espeak-ng may still speak it (robotic)")


def install_voice(lang: str, name: Optional[str] = None, catalog: Optional[dict] = None) -> str:
    """Download the best Piper voice for ``lang`` (or the voice ``name``) into VOICES_DIR."""
    import urllib.request
    catalog = catalog if catalog is not None else voice_catalog()
    code = lang.lower().split("-")[0].split("_")[0]
    rank = {"medium": 0, "high": 1, "low": 2, "x_low": 3}  # medium: natural and fast on a CPU
    names = [name] if name else sorted((k for k, v in catalog.items() if v["language"]["family"] == code),
                                        key=lambda k: (rank.get(catalog[k]["quality"], 9), k))
    if not names or names[0] not in catalog:
        return install_mms_voice(lang)
    key = names[0]
    os.makedirs(VOICES_DIR, exist_ok=True)
    for rel in catalog[key]["files"]:
        if not rel.endswith((".onnx", ".onnx.json")):
            continue
        dest = os.path.join(VOICES_DIR, os.path.basename(rel))
        if not os.path.isfile(dest):
            urllib.request.urlretrieve(PIPER_VOICES_URL + rel, dest + ".part")
            os.replace(dest + ".part", dest)
    return key


def play(wav: str) -> None:
    """Play a WAV file on the speakers."""
    if os.name == "nt":
        import winsound
        winsound.PlaySound(wav, winsound.SND_FILENAME)
        return
    for cmd in (["afplay", wav], ["aplay", "-q", wav], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", wav]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, check=False)
            return
    raise RuntimeError("no audio player found (aplay, afplay or ffplay)")


def translate_audio(path: str, target: str, source: str = "auto", out: Optional[str] = None,
                    speak_out: Optional[str] = None) -> Tuple[str, List[TranslationResult]]:
    """Transcribe ``path``, translate the transcript sentence by sentence and write it
    to ``out`` (default ``name.<target>.txt``). With ``speak_out`` also write speech."""
    text = transcribe(path, source)
    sentences = [s.strip() for s in _split_sentences(text) if s.strip()]
    results = get_engine().translate_batch(sentences, target=target, source=source) if sentences else []
    translation = " ".join(r.translation for r in results)
    stem = os.path.splitext(path)[0]
    out = out or f"{stem}.{target}.txt"
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(f"# original\n{text}\n\n# {target}\n{translation}\n")
    if speak_out:
        speak(translation, target, speak_out)
    return out, results


def _split_sentences(text: str) -> List[str]:
    parts, cur = [], ""
    for ch in text:
        cur += ch
        if ch in ".!?。！？؟":
            parts.append(cur)
            cur = ""
    if cur.strip():
        parts.append(cur)
    return parts


def record_chunks(seconds: float = 5.0, samplerate: int = 16000):
    """Yield WAV file paths, one per ``seconds`` of microphone audio, until interrupted."""
    import tempfile
    import wave
    try:
        import sounddevice as sd  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Live mode needs: pip install 'glyphbridge[mic]'") from exc
    folder = tempfile.mkdtemp(prefix="glyphbridge-mic-")
    n = 0
    while True:
        audio = sd.rec(int(seconds * samplerate), samplerate=samplerate, channels=1, dtype="int16")
        sd.wait()
        n += 1
        path = os.path.join(folder, f"chunk{n:04d}.wav")
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(audio.tobytes())
        yield path


def listen(target: str, source: str = "auto", seconds: float = 5.0, chunks=None, emit=print) -> int:
    """Live translation: transcribe and translate each audio chunk as it arrives.
    Returns the number of chunks that contained speech."""
    spoken = 0
    for path in (chunks if chunks is not None else record_chunks(seconds)):
        text = transcribe(path, source)
        if not text.strip():
            continue
        spoken += 1
        results = get_engine().translate_batch([text], target=target, source=source)
        mark = "\u26a0 " if results[0].flagged else ""
        emit(f"\U0001f399 {text}\n   \u2192 {mark}{results[0].translation}")
    return spoken


def record_utterance(max_seconds: float = 20.0, silence_seconds: float = 1.0, samplerate: int = 16000,
                     threshold: float = 0.015, wait_seconds: float = 30.0,
                     path: Optional[str] = None) -> Optional[str]:
    """Record one turn from the microphone: starts when someone speaks, stops after
    ``silence_seconds`` of quiet (or ``max_seconds`` of speech). Returns a WAV path, or None
    when nobody spoke within ``wait_seconds``."""
    import tempfile
    import wave
    try:
        import numpy as np  # type: ignore
        import sounddevice as sd  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Conversation mode needs: pip install 'glyphbridge[mic]'") from exc
    step = 0.1
    block = int(samplerate * step)
    frames, heard, quiet, waited, spoke = [], False, 0.0, 0.0, 0.0
    with sd.InputStream(samplerate=samplerate, channels=1, dtype="float32", blocksize=block) as stream:
        while True:
            data, _ = stream.read(block)
            loud = float(np.sqrt(np.mean(data ** 2))) > threshold
            if not heard:
                waited += step
                if loud:
                    heard = True
                elif waited >= wait_seconds:
                    return None
            if heard:
                frames.append(data.copy())
                spoke += step
                quiet = 0.0 if loud else quiet + step
                if quiet >= silence_seconds or spoke >= max_seconds:
                    break
    audio = (np.clip(np.concatenate(frames)[:, 0], -1, 1) * 32767).astype("int16")
    path = path or os.path.join(tempfile.mkdtemp(prefix="glyphbridge-talk-"), "turn.wav")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(audio.tobytes())
    return path


def pick_direction(text: str, a: str, b: str, last_source: Optional[str]) -> Tuple[str, str]:
    """Which of the two languages was spoken: the language detector when it names one of
    them, else the other person than last time (people take turns)."""
    from . import lid
    try:
        code = (lid.detect(text) or "").lower()
    except Exception:  # noqa: BLE001 - detection is optional here
        code = ""
    src = code if code in (a, b) else (b if last_source == a else a)
    return src, (b if src == a else a)


def _microphone_turns():
    while True:
        yield record_utterance()


def converse(a: str, b: str, turns=None, emit=print, voice: bool = True,
             max_turns: Optional[int] = None) -> int:
    """Two people, two languages (``a`` and ``b``), one device. Each turn is recorded,
    written down, translated into the other language and spoken aloud. ``turns`` yields
    WAV paths (default: the microphone). Returns the number of turns translated."""
    import tempfile
    a, b = a.lower(), b.lower()
    out_dir = tempfile.mkdtemp(prefix="glyphbridge-talk-")
    mute, last, done = set(), None, 0
    for path in (turns if turns is not None else _microphone_turns()):
        if path is None:
            continue
        text = transcribe(path, "auto").strip()
        if not text:
            continue
        src, tgt = pick_direction(text, a, b, last)
        result = get_engine().translate_batch([text], target=tgt, source=src)[0]
        last, done = src, done + 1
        mark = "\u26a0 " if result.flagged else ""
        emit(f"[{src}] {text}\n[{tgt}] {mark}{result.translation}")
        if voice and tgt not in mute:
            try:
                play(speak(result.translation, tgt, os.path.join(out_dir, f"turn{done:04d}.{tgt}.wav")))
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                mute.add(tgt)
                emit(f"(no speech for {tgt}: {exc}; shown as text only)")
        if max_turns and done >= max_turns:
            break
    return done
