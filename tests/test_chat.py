"""Patient chat assistant: floating widget, conversations, languages, record context, isolation and failures.

The OpenRouter call (ai._chat) is replaced by a recorder so the tests check exactly what would be sent to the
model and what is saved, without network access. Photos are synthetic scenes (tests/scenes.py).
"""
import json
import os
import re
import tempfile

import numpy as np
import pytest

from app import ai, create_app, db
from app.chat import auto_title, detect_language, target_language
from app.models import ChatConversation, ChatMessage, Scan
from tests.test_healing_progress import PPC, photo, sid_of, upload
from tests.test_tracking import jpg  # noqa: F401

NAME, EMAIL = "Zelda Quixote", "zelda.q@example.org"


class Recorder:
    def __init__(self):
        self.calls, self.reply, self.fail = [], "Your latest valid recorded measurement is shown in your record.", None

    def __call__(self, messages, **kw):
        if self.fail:
            raise ai.AIError(self.fail)
        self.calls.append(messages)
        return self.reply, "test/model"

    @property
    def system(self):
        return self.calls[-1][0]["content"]

    @property
    def context(self):
        return json.loads(self.system.split("Patient record (JSON, de-identified):\n", 1)[1])


@pytest.fixture
def env(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(ai, "_chat", rec)
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="test-key", REPORT_PDF_CORE_FONTS=True)
    return app, rec


def patient(app, name=NAME, email=EMAIL, location="Left heel"):
    c = app.test_client()
    c.post("/register", data=dict(name=name, email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def ask(c, text, conv=None, cid=None, language=None):
    body = {"content": text, "conversation_id": conv}
    if cid:
        body["client_id"] = cid
    if language:
        body["language"] = language
    return c.post("/my/chat/api/messages", json=body)


# --------------------------------------------------------------------------- widget & sidebar
def test_floating_assistant_on_every_patient_page_and_not_in_sidebar(env):
    app, _ = env
    c, wid = patient(app)
    sid_of(upload(c, wid, photo(5.0), "2026-11-01T09:00"))
    for path in ("/my/", "/my/profile", "/my/wounds", "/my/upload", "/my/timeline", "/my/treatments", "/my/journal",
                 "/my/reports", "/my/reminders", "/my/notifications", "/my/settings", "/my/help", "/my/assistant"):
        page = c.get(path).get_data(as_text=True)
        assert 'id="wscFab"' in page and "js/chatbot.js" in page and "css/chatbot.css" in page, path
        assert 'aria-label="Ask WoundScan AI"' in page
        assert "<span>AI Wound Assistant</span>" not in page, path       # sidebar entry removed
    assert 'data-autoopen="1"' in c.get("/my/assistant").get_data(as_text=True)  # old page opens the chat
    assert 'data-autoopen="0"' in c.get("/my/").get_data(as_text=True)
    assert 'data-api="/my/chat/api"' in c.get("/my/").get_data(as_text=True)


def test_clinicians_have_no_patient_chat(env):
    app, _ = env
    c = app.test_client()
    c.post("/register", data=dict(name="Dr C", email="c@x.org", password="password1", role="doctor"))
    assert "wscFab" not in c.get("/dashboard").get_data(as_text=True)
    assert c.get("/my/chat/api/conversations").status_code == 403
    assert ask(c, "hi").status_code == 403


def test_signed_out_requests_are_refused(env):
    app, rec = env
    c = app.test_client()
    assert c.get("/my/chat/api/conversations").status_code in (302, 401)
    assert ask(c, "hi").status_code in (302, 401) and not rec.calls


# --------------------------------------------------------------------------- language
@pytest.mark.parametrize("text,lang", [
    ("What is my latest wound measurement?", "en"),
    ("என் சமீபத்திய காய அளவு என்ன?", "ta"),
    ("నా తాజా గాయం కొలత ఏమిటి?", "te"),
    ("ನನ್ನ ಇತ್ತೀಚಿನ ಗಾಯದ ಅಳತೆ ಏನು?", "kn"),
    ("मेरे घाव का ताज़ा माप क्या है?", "hi"),
    ("என் wound size என்ன?", "ta"),
    ("12.5", None),
])
def test_language_detection(text, lang):
    assert detect_language(text) == lang


def test_target_language_and_titles():
    assert target_language("What changed?", "auto") == "auto"
    assert target_language("What changed?", "kn") == "kn"            # chosen language kept for English text
    assert target_language("என் அறிக்கை", "te") == "ta"              # the script the patient wrote in wins
    assert auto_title("Summarize my latest medical report", "en") == "Understanding My Medical Report"
    assert auto_title("When was my last dressing change?", "en") == "Dressing Change Information"
    assert auto_title("என் சமீபத்திய காய அளவு என்ன?", "ta") == "சமீபத்திய காய அளவு"
    assert auto_title("hello there", "en") == "Hello there"


@pytest.mark.parametrize("question,reply,lang,rule", [
    ("என் காயத்திற்கு என்ன சிகிச்சைகள் பதிவு செய்யப்பட்டுள்ளன?", "உங்கள் பதிவில் சிகிச்சை எதுவும் இல்லை.", "ta", "Reply in Tamil"),
    ("నా గాయానికి ఏ చికిత్సలు నమోదయ్యాయి?", "మీ రికార్డులో చికిత్సలు నమోదు కాలేదు.", "te", "Reply in Telugu"),
    ("ನನ್ನ ಗಾಯಕ್ಕೆ ಯಾವ ಚಿಕಿತ್ಸೆಗಳನ್ನು ದಾಖಲಿಸಲಾಗಿದೆ?", "ನಿಮ್ಮ ದಾಖಲೆಯಲ್ಲಿ ಚಿಕಿತ್ಸೆ ಇಲ್ಲ.", "kn", "Reply in Kannada"),
    ("मेरे घाव का कौन सा इलाज दर्ज है?", "आपके रिकॉर्ड में कोई इलाज दर्ज नहीं है।", "hi", "Reply in simple, everyday Hindi"),
    ("What treatments are recorded for my wound?", "No treatments are recorded.", "en", "Reply in the language of the patient's latest message"),
])
def test_reply_language_follows_the_patient(env, question, reply, lang, rule):
    app, rec = env
    c, _ = patient(app)
    rec.reply = reply
    d = ask(c, question).get_json()
    assert rule in rec.system
    assert d["assistant_message"]["language"] == lang and d["assistant_message"]["content"] == reply
    assert d["conversation"]["title"] == auto_title(question, lang if lang != "en" else "en")


def test_language_preference_persists(env):
    app, rec = env
    c, _ = patient(app)
    assert c.get("/my/chat/api/state").get_json()["language"] == "auto"
    assert c.put("/my/chat/api/preferences", json={"language": "te"}).status_code == 200
    assert c.put("/my/chat/api/preferences", json={"language": "fr"}).status_code == 400
    assert c.put("/my/chat/api/preferences", json={"language": "hi"}).status_code == 200
    assert c.get("/my/chat/api/state").get_json()["language"] == "hi"
    assert c.put("/my/chat/api/preferences", json={"language": "te"}).status_code == 200
    assert c.get("/my/chat/api/state").get_json()["language"] == "te"
    ask(c, "What is my latest measurement?")
    assert "Reply in Telugu" in rec.system and "explicitly asks for a different one" in rec.system


# --------------------------------------------------------------------------- record context
def test_context_holds_real_records_and_no_estimates_or_identifiers(env):
    app, rec = env
    c, wid = patient(app)
    s1 = sid_of(upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="detected-ruler"))
    s2 = sid_of(upload(c, wid, photo(5.0), "2026-11-08T09:00"))                      # no confirmed scale
    s3 = sid_of(upload(c, wid, photo(4.0, ruler=True), "2026-11-15T09:00", ppc=PPC, source="manual-ruler"))
    c.post(f"/wounds/{wid}/treatments", data=dict(applied_on="2026-11-09", event="reapplication", product="Scaffold X",
                                                  exudate="low", pain_score="3", notes="changed at clinic"))
    c.post("/my/medical-history", data=dict(conditions="Type 2 diabetes", allergies="Penicillin"))
    c.post("/my/medications", data=dict(name="Metformin", dosage="500 mg"))
    with app.app_context():
        rows = {s.id: s for s in Scan.query.all()}
        a1, a2, a3 = rows[s1].area_cm2, rows[s2].area_cm2, rows[s3].area_cm2
        mrn = rows[s1].wound.patient.mrn
    assert a2 > 0  # an outline estimate is stored for the uncalibrated photo ...

    ask(c, "Summarize everything recorded about my wound")      # no topic keyword -> whole record
    ctx, blob = rec.context, rec.system
    for secret in (NAME, EMAIL, mrn, "Zelda"):
        assert secret not in json.dumps(rec.calls, ensure_ascii=False), secret
    w = ctx["wounds"][0]
    assert w["photos"]["check_ins"] == 3 and w["photos"]["with_physical_measurement"] == 2
    assert [m["area_cm2"] for m in w["valid_measurements"]] == [round(a1, 2), round(a3, 2)]
    ph = w["check_in_photos"]
    assert [p["photo_no"] for p in ph] == [1, 2, 3] and ph[1]["captured"].startswith("2026-11-08")
    assert ph[1]["physical_measurement"] is None and ph[1]["outline_found"] is True
    assert f"{round(a2, 2)}" not in blob                       # ... but never reaches the model
    ch = w["measurement_changes"]["latest_vs_initial"]
    assert ch["difference_cm2"] == round(a3 - a1, 2) and ch["direction"] == "decreased" and ch["days_between"] == 14
    assert w["measurement_changes"]["latest_vs_previous"]["from"]["area_cm2"] == round(a1, 2)  # previous VALID one
    assert w["treatment_and_dressing_log"][0]["product"] == "Scaffold X"
    assert w["last_dressing_event"] == {"date": "2026-11-09", "event": "reapplication"}
    assert ctx["profile"]["recorded_allergies"] == "Penicillin"
    assert ctx["medications"][0]["name"] == "Metformin" and "patient-reported" in ctx["medications"][0]["source"]
    assert ctx["medical_reports"] == "no medical reports have been generated yet"
    assert ctx["daily_wound_journal"] == "no journal entries written yet"
    assert "never as clinical findings" in blob
    assert ph[0]["ai_photo_review"] == "not run for this photo"


def test_failed_detection_is_not_zero_or_healed(env):
    app, rec = env
    c, wid = patient(app)
    blank = np.full((600, 800, 3), (170, 190, 215), np.uint8)
    upload(c, wid, blank, "2026-11-02T10:00")
    ask(c, "What does my latest wound photograph show?")
    p = rec.context["wounds"][0]["check_in_photos"][-1]
    assert p["physical_measurement"] is None and p["outline_found"] is False
    assert "not measured" in p["analysis_result"].lower() or "not detected" in p["analysis_result"].lower()
    assert '"area_cm2": 0' not in rec.system
    assert "not a measurement of zero" in rec.system and "does not mean the wound has healed" in rec.system


def test_new_photos_and_reports_reach_the_assistant(env):
    app, rec = env
    c, wid = patient(app)
    sid_of(upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler"))
    conv = ask(c, "How many photographs have I uploaded?").get_json()["conversation"]["id"]
    assert rec.context["wounds"][0]["photos"]["check_ins"] == 1
    # a follow-up photo uploaded later, then two reports
    s2 = sid_of(upload(c, wid, photo(4.5, ruler=True), "2026-11-20T09:00", ppc=PPC, source="manual-ruler"))
    ask(c, "And now?", conv)
    w = rec.context["wounds"][0]
    assert w["photos"]["check_ins"] == 2 and w["check_in_photos"][-1]["captured"].startswith("2026-11-20")
    assert w["measurement_changes"]["latest_vs_previous"]["to"]["date"].startswith("2026-11-20")
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    ask(c, "Compare my previous and latest reports", conv)
    reps = rec.context["medical_reports"]
    assert [r["version"] for r in reps] == [2, 1] and [r["latest_for_wound"] for r in reps] == [True, False]
    assert reps[0]["contents"]["photos_with_valid_measurement"] == 2 and "contents" in reps[1]
    assert reps[0]["clinician_review"] == "not reviewed by a clinician yet"
    assert reps[0]["contents"]["summary_paragraphs"]
    with app.app_context():
        assert db.session.get(Scan, s2).measured


def test_only_relevant_sections_are_sent(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(5.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    c.post("/my/medications", data=dict(name="Paracetamol"))
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    ask(c, "How many photos have I uploaded?")
    ctx = rec.context
    assert "medications" not in ctx and "contents" not in ctx["medical_reports"][0]   # metadata only
    assert "treatment_and_dressing_log" not in ctx["wounds"][0]
    ask(c, "What medicines are recorded?")
    assert rec.context["medications"][0]["name"] == "Paracetamol"


# --------------------------------------------------------------------------- conversations
def test_follow_up_questions_carry_the_conversation(env):
    app, rec = env
    c, _ = patient(app)
    rec.reply = "Your latest valid recorded measurement is 4.10 cm²."
    d1 = ask(c, "What is my latest wound measurement?").get_json()
    conv = d1["conversation"]["id"]
    assert d1["conversation"]["title"] == "Latest Wound Measurement"
    rec.reply = "Your previous valid measurement was 5.20 cm²."
    ask(c, "What was the previous measurement?", conv)
    rec.reply = "It decreased by 1.10 cm²."
    ask(c, "Has the area changed?", conv)
    sent = rec.calls[-1]
    assert [m["role"] for m in sent[1:]] == ["user", "assistant", "user", "assistant", "user"]
    assert sent[2]["content"] == "Your latest valid recorded measurement is 4.10 cm²." and sent[-1]["content"] == "Has the area changed?"
    # previous question's topic carries over ("Has the area changed?" -> measurement & progress)
    assert "valid_measurements" in rec.context["wounds"][0]
    # survives a new session (refresh / sign in again)
    c2 = app.test_client()
    c2.post("/login", data=dict(email=EMAIL, password="password1"))
    d = c2.get(f"/my/chat/api/conversations/{conv}").get_json()
    assert [m["role"] for m in d["messages"]] == ["user", "assistant"] * 3
    assert d["messages"][-1]["content"] == "It decreased by 1.10 cm²." and d["conversation"]["title"] == "Latest Wound Measurement"
    assert [x["id"] for x in c2.get("/my/chat/api/conversations").get_json()["conversations"]] == [conv]


def test_patients_cannot_reach_each_others_chats_or_records(env):
    app, rec = env
    a, wa = patient(app, "Ann Alpha", "ann@x.org", location="Left heel")
    upload(a, wa, photo(5.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    conv = ask(a, "What is my latest wound measurement?").get_json()["conversation"]["id"]
    b, _ = patient(app, "Bob Beta", "bob@x.org", location="Right elbow")
    assert b.get(f"/my/chat/api/conversations/{conv}").status_code == 404
    assert b.patch(f"/my/chat/api/conversations/{conv}", json={"title": "x"}).status_code == 404
    assert b.delete(f"/my/chat/api/conversations/{conv}").status_code == 404
    assert b.post(f"/my/chat/api/conversations/{conv}/retry").status_code == 404
    assert ask(b, "hi", conv).status_code == 404
    assert b.get("/my/chat/api/conversations").get_json()["conversations"] == []
    assert b.get("/my/chat/api/conversations?q=measurement").get_json()["conversations"] == []
    ask(b, "What wounds do I have?")
    ctx = json.dumps(rec.context)
    assert "Right elbow" in ctx and "Left heel" not in ctx and "Ann" not in ctx
    with app.app_context():
        assert db.session.get(ChatConversation, conv).title == "Latest Wound Measurement"


def test_rename_archive_search_and_delete(env):
    app, _ = env
    c, _ = patient(app)
    one = ask(c, "When was my last dressing change?").get_json()["conversation"]["id"]
    two = ask(c, "Summarize my latest medical report").get_json()["conversation"]["id"]
    lst = lambda q="", arch=0: [x["id"] for x in c.get(f"/my/chat/api/conversations?archived={arch}&q={q}").get_json()["conversations"]]
    assert lst() == [two, one]                                   # newest first
    assert c.patch(f"/my/chat/api/conversations/{one}", json={"title": "  "}).status_code == 400
    assert c.patch(f"/my/chat/api/conversations/{one}", json={"title": "Bandage questions"}).get_json()["conversation"]["title"] == "Bandage questions"
    assert lst("bandage") == [one] and lst("dressing") == [one]  # title or message text
    c.patch(f"/my/chat/api/conversations/{two}", json={"archived": True})
    assert lst() == [one] and lst(arch=1) == [two]
    assert c.delete(f"/my/chat/api/conversations/{one}").get_json()["ok"]
    assert c.get(f"/my/chat/api/conversations/{one}").status_code == 404
    with app.app_context():
        assert ChatMessage.query.filter_by(conversation_id=one).count() == 0
    ask(c, "One more thing", two)                                # replying un-archives
    assert lst() == [two]
    with app.app_context():
        assert db.session.get(ChatConversation, two).title == "Understanding My Medical Report"  # auto title kept


# --------------------------------------------------------------------------- failures
def test_ai_failure_retry_and_duplicate_protection(env):
    app, rec = env
    c, _ = patient(app)
    assert ask(c, "   ").status_code == 400
    rec.fail = "The free AI models are busy right now (rate limit). Wait a minute and try again."
    r = ask(c, "How has my wound area changed?", cid="abc-1")
    d = r.get_json()
    assert r.status_code == 502 and d["retry"] and d["user_message"]["status"] == "failed" and "busy" in d["error"]
    conv = d["conversation"]["id"]
    assert c.post(f"/my/chat/api/conversations/{conv}/retry").status_code == 502
    rec.fail = None
    rec.reply = "Here is what changed."
    r = c.post(f"/my/chat/api/conversations/{conv}/retry")
    assert r.status_code == 200 and r.get_json()["assistant_message"]["content"] == "Here is what changed."
    assert c.post(f"/my/chat/api/conversations/{conv}/retry").status_code == 400     # nothing left to retry
    n = len(rec.calls)
    again = ask(c, "How has my wound area changed?", cid="abc-1").get_json()      # same click delivered twice
    assert again["duplicate"] and len(rec.calls) == n
    with app.app_context():
        assert ChatMessage.query.filter_by(conversation_id=conv, role="user").count() == 1
        assert [m.status for m in ChatMessage.query.filter_by(conversation_id=conv).order_by(ChatMessage.id)] == ["answered", "ok"]
        # a question still waiting for its answer blocks a second one in the same chat
        db.session.add(ChatMessage(conversation_id=conv, role="user", content="wait", status="pending", client_id="p-1"))
        db.session.commit()
    assert ask(c, "Another", conv).status_code == 409
    assert ask(c, "wait", conv, cid="p-1").status_code == 409


def test_no_ai_key_means_no_fake_answer(env, monkeypatch):
    app, rec = env
    c, _ = patient(app)
    app.config["OPENROUTER_API_KEY"] = ""
    r = ask(c, "What is my latest measurement?")
    assert r.status_code == 503 and not rec.calls
    assert c.get("/my/chat/api/state").get_json()["ai_enabled"] is False
    with app.app_context():
        assert ChatConversation.query.count() == 0


def test_long_histories_are_paged(env):
    app, _ = env
    c, _ = patient(app)
    conv = ask(c, "first").get_json()["conversation"]["id"]
    for i in range(35):
        ask(c, f"question {i}", conv)
    d = c.get(f"/my/chat/api/conversations/{conv}").get_json()
    assert len(d["messages"]) == 60 and d["more"]
    ids = [m["id"] for m in d["messages"]]
    assert ids == sorted(ids)
    older = c.get(f"/my/chat/api/conversations/{conv}?before={ids[0]}").get_json()
    assert len(older["messages"]) == 12 and not older["more"] and older["messages"][-1]["id"] < ids[0]


def test_mixed_script_reply_is_retried_once(env):
    app, rec = env
    c, _ = patient(app)
    replies = iter(["ನಿಮ್ಮ ದಾಖಲೆಯಲ್ಲಿ குறிப்பு ಇಲ್ಲ.", "ನಿಮ್ಮ ದಾಖಲೆಯಲ್ಲಿ ಚಿಕಿತ್ಸೆ ಇಲ್ಲ."])

    def chat(messages, **kw):
        rec.calls.append(messages)
        return next(replies), "test/model"

    import app.ai as ai_mod
    ai_mod._chat = chat
    d = ask(c, "ನನ್ನ ಗಾಯಕ್ಕೆ ಯಾವ ಚಿಕಿತ್ಸೆಗಳನ್ನು ದಾಖಲಿಸಲಾಗಿದೆ?").get_json()
    assert d["assistant_message"]["content"] == "ನಿಮ್ಮ ದಾಖಲೆಯಲ್ಲಿ ಚಿಕಿತ್ಸೆ ಇಲ್ಲ." and len(rec.calls) == 2
    assert "mixed scripts" in rec.calls[1][0]["content"]


def test_romanised_question_gets_title_in_reply_language(env):
    app, rec = env
    c, _ = patient(app)
    rec.reply = "உங்கள் நான்கு புகைப்படங்கள் உள்ளன."
    d = ask(c, "en photo la enna theriyudhu?").get_json()
    assert d["assistant_message"]["language"] == "ta" and d["conversation"]["title"] == "என் காயப் புகைப்படங்கள்"


def test_hindi_is_a_full_reply_language():
    from app.chat import MED_FALLBACK, TITLES, mixed_script
    assert all("hi" in t for t in TITLES.values()) and "hi" in MED_FALLBACK
    assert auto_title("मेरी मेडिकल रिपोर्ट क्या कहती है?", "hi") == "मेरी मेडिकल रिपोर्ट"
    assert not mixed_script("आपका घाव W-0009 पहले से छोटा दिखता है, 12% कम लाली।", "hi")
    assert mixed_script("आपका घाव ठीक हो रहा है, காயம் சிறியது", "hi")             # Tamil letters in a Hindi answer
    assert mixed_script("உங்கள் காயம் घाव சிறியது", "ta")                           # Hindi letters in a Tamil answer
