"""Listen button: answers are read aloud from audio the server makes (offline Windows voice for English, online
neural voices for Hindi/Tamil/Telugu/Kannada). Voices are faked here so the tests need no network or sound."""
import os
import sys

import pytest

from app import speech
from tests.test_chat import ask, env, patient  # noqa: F401


@pytest.fixture
def fake_voices(monkeypatch):
    made = []

    def offline(text, out):
        made.append(("offline", text))
        with open(out, "wb") as f:
            f.write(b"RIFF" + b"\0" * 2000)

    def online(text, voice, out):
        made.append((voice, text))
        with open(out, "wb") as f:
            f.write(b"ID3" + b"\0" * 2000)
    monkeypatch.setattr(speech, "_offline_english", offline)
    monkeypatch.setattr(speech, "_online", online)
    return made


def _answer_id(c, text="Hello", language=None):
    return ask(c, text, language=language).get_json()["assistant_message"]["id"]


def test_english_answer_is_read_by_the_offline_voice_and_cached(env, fake_voices):
    app, rec = env
    rec.reply = "That's encouraging! ❤️ Your wound is **4.11 cm²** & looks better.\n- Keep recording."
    c, _ = patient(app)
    mid = _answer_id(c)
    r = c.get(f"/my/chat/api/messages/{mid}/speech?lang=en")
    assert r.status_code == 200 and r.mimetype == "audio/wav"
    kind, text = fake_voices[0]
    assert kind == "offline"
    assert "❤" not in text and "**" not in text and "square centimetres" in text and " and " in text
    c.get(f"/my/chat/api/messages/{mid}/speech?lang=en")
    assert len(fake_voices) == 1          # second Listen plays the cached audio


@pytest.mark.parametrize("lang,voice", [("hi", "hi-IN-SwaraNeural"), ("ta", "ta-IN-PallaviNeural"),
                                        ("te", "te-IN-ShrutiNeural"), ("kn", "kn-IN-SapnaNeural")])
def test_indian_languages_use_the_matching_online_voice(env, fake_voices, lang, voice):
    app, rec = env
    rec.reply = "आपका घाव ठीक हो रहा है।"
    c, _ = patient(app)
    mid = _answer_id(c)
    r = c.get(f"/my/chat/api/messages/{mid}/speech?lang={lang}")
    assert r.status_code == 200 and r.mimetype == "audio/mpeg"
    assert fake_voices[-1][0] == voice


def test_only_the_patients_own_answers_can_be_heard(env, fake_voices):
    app, _ = env
    c, _ = patient(app)
    mid = _answer_id(c)
    other, _ = patient(app, name="Other Person", email="other@example.org")
    assert other.get(f"/my/chat/api/messages/{mid}/speech?lang=en").status_code == 404
    assert c.get(f"/my/chat/api/messages/{mid - 1}/speech?lang=en").status_code == 404   # the question itself
    app.test_client().get("/logout")
    assert app.test_client().get(f"/my/chat/api/messages/{mid}/speech").status_code in (302, 401)
    assert not fake_voices


def test_voice_failure_returns_a_clear_error_so_the_browser_voice_can_take_over(env, monkeypatch):
    app, _ = env
    c, _ = patient(app)
    mid = _answer_id(c)

    def down(text, voice, out):
        raise speech.SpeechError("The online voice didn't respond. It needs an internet connection.")
    monkeypatch.setattr(speech, "_online", down)
    r = c.get(f"/my/chat/api/messages/{mid}/speech?lang=hi")
    assert r.status_code == 503 and "internet" in r.get_json()["error"]


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows voices only")
def test_real_offline_english_voice_makes_a_wav(env):
    app, _ = env
    with app.app_context():
        try:
            path, mime = speech.audio_for("Thank you for updating your wound record.", "en")
        except speech.SpeechError as e:
            pytest.skip(str(e))
        assert mime == "audio/wav" and os.path.getsize(path) > 10000
        with open(path, "rb") as f:
            assert f.read(4) == b"RIFF"
