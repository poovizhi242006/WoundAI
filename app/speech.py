"""Read-aloud audio for the AI Wound Assistant, made on the server so Listen does not depend on the browser's
speech engine (which can stall silently on some PCs).

English  -> the Windows voices installed on this computer (System.Speech, offline; nothing leaves the machine).
            On a non-Windows server (e.g. Railway) English uses the online en-IN voice through edge-tts.
Hindi, Tamil, Telugu, Kannada -> Microsoft's online neural voices through the edge-tts package (the same voices
Edge's own "Online (Natural)" voices use). Only the answer text is sent: no name, no record, no account.

Audio is cached per text+voice, so pressing Listen again on the same answer plays at once."""
import asyncio
import hashlib
import os
import re
import subprocess
import sys
import tempfile

from flask import current_app

ONLINE_VOICES = {"hi": "hi-IN-SwaraNeural", "ta": "ta-IN-PallaviNeural", "te": "te-IN-ShrutiNeural",
                 "kn": "kn-IN-SapnaNeural"}
ONLINE_ENGLISH = "en-IN-NeerjaNeural"   # English on a non-Windows server
OFFLINE_VOICES = ("Microsoft Zira Desktop", "Microsoft David Desktop")   # tried in order; any installed English voice after
MAX_CHARS = 5000
TIMEOUT = 45


class SpeechError(Exception):
    pass


_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿️‍]")


def speakable(text, lang):
    """The same clean-up the browser used before reading aloud: no emoji, markdown, links or symbols."""
    t = _EMOJI.sub("", text or "")
    t = t.replace("**", "")
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)
    t = re.sub(r"^#{1,6}\s+", "", t, flags=re.M)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[`_~#>|<]", " ", t)
    if lang == "en":
        t = t.replace("cm²", " square centimetres").replace(" & ", " and ").replace("&", " and ")
    else:
        t = t.replace("²", "2").replace("&", " ")
    t = re.sub(r"[–—]", ", ", t)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]
    # a full stop at the end of each line gives the voice a natural pause between bullet points
    lines = [ln if re.search(r"[.!?।:]$", ln) else ln + "." for ln in lines if re.search(r"\w", ln)]
    return "\n".join(lines)[:MAX_CHARS]


def _cache_dir():
    d = current_app.config.get("SPEECH_CACHE") or os.path.join(current_app.config["UPLOAD_FOLDER"], "speech")
    os.makedirs(d, exist_ok=True)
    return d


def _offline_english(text, out):
    if not sys.platform.startswith("win"):
        raise SpeechError("No offline English voice on this server.")
    fd, src = tempfile.mkstemp(suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        names = ",".join(f"'{v}'" for v in OFFLINE_VOICES)
        # the text is read from a file, never placed in the command line
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$have = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo });"
            f"$pick = @({names}) | Where-Object {{ $n = $_; $have | Where-Object {{ $_.Name -eq $n }} }} | Select-Object -First 1;"
            "if (-not $pick) { $pick = ($have | Where-Object { $_.Culture.Name -like 'en-*' } | Select-Object -First 1).Name }"
            "if (-not $pick) { exit 3 }"
            "$s.SelectVoice($pick); $s.Rate = -1;"
            "$s.SetOutputToWaveFile($env:WS_OUT);"
            "$s.Speak([IO.File]::ReadAllText($env:WS_SRC, [Text.Encoding]::UTF8)); $s.Dispose()"
        )
        env = dict(os.environ, WS_OUT=out, WS_SRC=src)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                           capture_output=True, timeout=TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 1000:
            raise SpeechError("The English voice on this computer could not make the audio.")
    except subprocess.TimeoutExpired:
        raise SpeechError("The English voice took too long.")
    finally:
        try:
            os.remove(src)
        except OSError:
            pass


def _online(text, voice, out):
    try:
        import edge_tts
    except ImportError:
        raise SpeechError("Online voices are not installed on the server (pip install edge-tts).")

    async def go():
        await asyncio.wait_for(edge_tts.Communicate(text, voice, rate="-8%").save(out), TIMEOUT)
    try:
        asyncio.run(go())
    except Exception as e:  # network down, service busy, timeout
        try:
            os.remove(out)
        except OSError:
            pass
        raise SpeechError("The online voice didn't respond. It needs an internet connection.") from e
    if not os.path.exists(out) or os.path.getsize(out) < 500:
        raise SpeechError("The online voice sent no audio.")


def audio_for(text, lang):
    """Returns (path, mimetype) of a cached audio file for this text, making it if needed."""
    text = speakable(text, lang)
    if not re.search(r"\w", text):
        raise SpeechError("There is nothing to read aloud.")
    if lang in ONLINE_VOICES:
        voice, ext, mime = ONLINE_VOICES[lang], "mp3", "audio/mpeg"
    elif not sys.platform.startswith("win"):
        # Linux hosting (e.g. Railway) has no Windows voices: English uses the online Indian-English voice instead
        voice, ext, mime = ONLINE_ENGLISH, "mp3", "audio/mpeg"
    else:
        voice, ext, mime = "offline-en", "wav", "audio/wav"
    key = hashlib.sha256(f"{voice}\n{text}".encode("utf-8")).hexdigest()[:40]
    path = os.path.join(_cache_dir(), f"{key}.{ext}")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path, mime
    tmp = f"{path}.{os.getpid()}.part"
    if ext == "wav":
        _offline_english(text, tmp)
    else:
        _online(text, voice, tmp)
    os.replace(tmp, path)
    return path, mime
