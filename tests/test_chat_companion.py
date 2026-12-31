"""Patient-companion behaviour of the chat assistant: healing-progress evidence, plain-language reasons, wound
focus, report honesty, the healing-claim check on replies, and the friendly prompt.

Like tests/test_chat.py, the OpenRouter call (ai._chat) is replaced by a recorder, so these tests check exactly
which saved records reach the model and what is stored, without network access.
"""
import json
from datetime import date

import numpy as np
import pytest

from app import ai
from app.chat import overclaims, topics_for, wound_in_question
from app.models import Scan
from tests.test_chat import env, patient, ask  # noqa: F401  (fixture + helpers)
from tests.test_daily_journal import entry
from tests.test_healing_progress import PPC, photo, sid_of, upload


class Script:
    """Recorder that returns scripted replies in order (last one repeats)."""

    def __init__(self, rec, replies):
        self.rec, self.replies, self.calls = rec, list(replies), []

    def __call__(self, messages, **kw):
        self.calls.append(messages)
        self.rec.calls.append(messages)
        return (self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]), "test/model"


def progress(rec, i=0):
    return rec.context["wounds"][i]["healing_progress"]


def add_wound(c, location):
    import re
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    return int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


# --------------------------------------------------------------------------- the 10 test questions reach the right records
QUESTIONS = {
    "What is my current wound condition?": {"progress"},
    "Is my wound healing compared with my previous photos?": {"progress", "photo"},
    "Is my wound healing quickly?": {"progress"},
    "What changes happened between my first and latest photos?": {"progress", "photo"},
    "What does my latest medical report say?": {"report"},
    "Do I have any prescribed medication?": {"medication"},
    "What was my previous wound measurement?": {"measurement", "progress"},
    "Why couldn't you measure my latest photo?": {"measurement", "photo"},
    "What treatment information is recorded?": {"treatment"},
    "What should I do if I notice increasing redness or swelling?": {"symptoms"},
}


@pytest.mark.parametrize("q,need", QUESTIONS.items())
def test_patient_questions_retrieve_the_relevant_sections(q, need):
    assert need <= topics_for(q), (q, topics_for(q))


# --------------------------------------------------------------------------- healing progress evidence
def test_measured_reduction_is_reported_from_confirmed_sizes_only(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="detected-ruler")
    upload(c, wid, photo(5.5), "2026-11-08T09:00")                                   # outline only, no scale
    upload(c, wid, photo(4.0, ruler=True), "2026-11-15T09:00", ppc=PPC, source="manual-ruler")
    with app.app_context():
        a = sorted((s.taken_at, s.area_cm2) for s in Scan.query.all())
    ask(c, "Is my wound getting better?")
    p = progress(rec)
    assert p["evidence"] == "measured_smaller" and p["photos_in_order"] == 3
    cmp = p["confirmed_size_first_vs_latest"]
    assert cmp["from"]["date"].startswith("2026-11-01") and cmp["to"]["date"].startswith("2026-11-15")
    assert cmp["from"]["area_cm2"] == round(a[0][1], 2) and cmp["to"]["area_cm2"] == round(a[2][1], 2)
    assert cmp["result"] == "smaller" and cmp["days_between"] == 14 and "average_change_per_week_pct" in cmp
    assert "not say the wound is healed" in p["how_to_answer"]
    assert f"{round(a[1][1], 2)}" not in rec.system                      # the unscaled outline never becomes a size
    assert p["first_photo"]["confirmed_size_cm2"] == round(a[0][1], 2)
    assert "fast or slow" in p["speed"]


def test_two_photos_without_confirmed_sizes_are_compared_visually_only(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(6.0), "2026-11-01T09:00")
    upload(c, wid, photo(4.0), "2026-11-10T09:00")
    ask(c, "Is my wound healing compared with my two photos?")
    p = progress(rec)
    assert p["evidence"] == "visual_compared" and "confirmed_size_first_vs_latest" not in p
    assert "confirmed_size_cm2" not in p["first_photo"] and "confirmed_size_cm2" not in p["latest_photo"]
    assert "appearance (tissue colours) was analysed" in p["latest_photo"]["what_the_analysis_found"]
    assert "what_would_help" not in p["latest_photo"]                       # no ruler request for a progress question
    assert "COMPARE the photos" in p["how_to_answer"] and len(p["visual_progress"]["analysed_photos"]) == 2


def test_newest_unmeasured_photo_is_not_presented_as_the_current_size(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    upload(c, wid, photo(5.0, ruler=True), "2026-11-08T09:00", ppc=PPC, source="manual-ruler")
    upload(c, wid, np.full((600, 800, 3), (170, 190, 215), np.uint8), "2026-11-15T09:00")  # failed detection
    ask(c, "Why couldn't you measure my latest photo?")
    p = progress(rec)
    assert p["evidence"] == "measured_smaller"
    assert "newest photo (2026-11-15" in p["newest_photo_has_no_confirmed_size"]
    latest = p["latest_photo"]
    assert "confirmed_size_cm2" not in latest and "no size was recorded" in latest["what_the_analysis_found"]
    assert '"area_cm2": 0' not in rec.system and '"confirmed_size_cm2": 0' not in rec.system
    photo3 = rec.context["wounds"][0]["check_in_photos"][-1]
    assert photo3["physical_measurement"] is None and "no size was recorded" in photo3["in_simple_words"]


def test_larger_measurement_and_reported_symptoms_are_concerns_not_good_news(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(4.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    upload(c, wid, photo(6.0, ruler=True), "2026-11-08T09:00", ppc=PPC, source="manual-ruler")
    entry(c, wid, entry_date=date.today().isoformat(), pain="8", redness="increased", swelling="present")
    ask(c, "Is my wound healing?")
    p = progress(rec)
    assert p["evidence"] == "measured_larger" and "Do not soften it" in p["how_to_answer"]
    items = json.dumps(p["concerns_to_mention"])
    assert "larger than the one before it" in items
    assert "pain 8/10" in items and "redness" in items and "reported by the patient" in items


def test_one_or_no_photo(env):
    app, rec = env
    c, wid = patient(app)
    ask(c, "Is my wound getting better?")
    assert progress(rec)["evidence"] == "no_photos" and rec.context["recent_activity"]["last_photo_added"] == "no photos yet"
    upload(c, wid, photo(5.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    ask(c, "Is my wound getting better?")
    p = progress(rec)
    assert p["evidence"] == "one_measurement" and p["only_confirmed_size"]["date"].startswith("2026-11-01")
    assert "thank the patient" in rec.context["recent_activity"]["note"]       # just uploaded: thank them


# --------------------------------------------------------------------------- which wound
def test_question_is_tied_to_the_named_wound_and_wounds_never_mix(env):
    app, rec = env
    c, heel = patient(app, location="Left heel")
    knee = add_wound(c, "Right knee")
    upload(c, heel, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    upload(c, heel, photo(4.0, ruler=True), "2026-11-09T09:00", ppc=PPC, source="manual-ruler")
    upload(c, knee, photo(3.0), "2026-11-05T09:00")
    ask(c, "Is my knee wound getting better?")
    ctx = rec.context
    assert ctx["wound_in_question"].startswith(f"W-{knee:04d}")
    by_code = {w["wound_code"]: w["healing_progress"] for w in ctx["wounds"]}
    assert by_code[f"W-{heel:04d}"]["photos_in_order"] == 2 and by_code[f"W-{heel:04d}"]["evidence"] == "measured_smaller"
    assert by_code[f"W-{knee:04d}"]["photos_in_order"] == 1 and by_code[f"W-{knee:04d}"]["evidence"] == "single_photo"
    ask(c, "Is my wound getting better?")
    assert rec.context["wound_in_question"].startswith("not clear")
    with app.app_context():
        from app.models import Wound
        ws = Wound.query.order_by(Wound.id).all()
        assert wound_in_question("how is the heel?", ws).id == heel
        assert wound_in_question(f"what about W-{knee:04d}", ws).id == knee
        assert wound_in_question("how are you?", ws) is None


def test_progress_never_includes_another_patients_records(env):
    app, rec = env
    a, wa = patient(app)
    upload(a, wa, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    upload(a, wa, photo(4.0, ruler=True), "2026-11-09T09:00", ppc=PPC, source="manual-ruler")
    b, wb = patient(app, name="Other Person", email="other@example.org", location="Right arm")
    ask(b, "Is my wound getting better? Compare my photos.")
    ctx = rec.context
    assert len(ctx["wounds"]) == 1 and ctx["wounds"][0]["wound_code"] == f"W-{wb:04d}"
    assert ctx["wounds"][0]["healing_progress"]["evidence"] == "no_photos"
    assert f"W-{wa:04d}" not in rec.system


# --------------------------------------------------------------------------- reports and medicines
def test_unreviewed_report_and_absent_prescriptions_are_stated_plainly(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(5.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    c.post("/my/medications", data=dict(name="Paracetamol", dosage="500 mg"))
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    ask(c, "What does my latest medical report say? Do I have any prescribed medication?")
    rep = rec.context["medical_reports"][0]
    assert rep["latest_for_wound"] and rep["report_no"]
    assert rep["clinician_review"] == "not reviewed by a clinician yet"
    assert "awaiting clinician review" in rep["review_note"] and "Never say a doctor" in rep["review_note"]
    assert rep["contents"]["prescriptions"] == "no prescription verified by a clinician is recorded in this report"
    assert rep["contents"]["medications"]["patient_reported"] == ["Paracetamol"]
    med = rec.context["medications"][0]
    assert med["name"] == "Paracetamol" and "not verified" in med["source"]


# --------------------------------------------------------------------------- reply honesty check
def test_unsupported_healing_claim_is_rewritten_once(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(6.0), "2026-11-01T09:00")
    upload(c, wid, photo(4.0), "2026-11-10T09:00")
    script = Script(rec, ["Great news! Your wound is healing well and getting smaller. ❤️",
                          "Thank you for sharing your photos! ❤️ I can compare how they look, but I don't yet have "
                          "confirmed size measurements for both photos, so I can't reliably say how much your wound "
                          "has reduced."])
    ai._chat = script  # the env fixture's monkeypatch restores the original afterwards
    d = ask(c, "Is my wound healing compared with my two photos?").get_json()
    assert len(script.calls) == 2
    assert "does not support" in script.calls[1][0]["content"] and "Your wound is healing well" in script.calls[1][0]["content"]
    assert d["assistant_message"]["content"].startswith("Thank you for sharing your photos!")


def test_supported_reduction_wording_is_not_flagged(env):
    app, rec = env
    c, wid = patient(app)
    upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler")
    upload(c, wid, photo(4.0, ruler=True), "2026-11-10T09:00", ppc=PPC, source="manual-ruler")
    text = ("That's encouraging! ❤️ Your latest recorded wound measurement is smaller than your earlier measurement. "
            "This suggests a reduction in wound size. Your doctor or nurse can confirm how well it is healing.")
    script = Script(rec, [text])
    ai._chat = script
    d = ask(c, "Is my wound getting better?").get_json()
    assert len(script.calls) == 1 and d["assistant_message"]["content"] == text


@pytest.mark.parametrize("text,evidence,closed,flagged", [
    ("Your wound is healing nicely!", "measured_smaller", False, True),
    ("It looks infected.", "visual_compared", False, True),
    ("Your wound is getting smaller.", "visual_compared", False, True),
    ("Your wound is getting smaller.", "measured_smaller", False, False),
    ("Your wound has completely healed.", "measured_smaller", False, True),
    ("Your wound has completely healed.", "measured_smaller", True, False),
    ("I can't say whether your wound is healing yet.", "visual_compared", False, False),
    ("Only your nurse can confirm if it is healing.", "visual_compared", False, False),
    ("It's better to keep the dressing clean and dry.", "visual_compared", False, False),
])
def test_overclaim_detection(text, evidence, closed, flagged):
    ctx = {"wounds": [{"status": "closed" if closed else "active", "healing_progress": {"evidence": evidence}}]}
    assert bool(overclaims(text, ctx)) is flagged


def test_non_english_replies_are_not_rechecked_by_english_patterns(env):
    app, rec = env
    c, wid = patient(app)
    script = Script(rec, ["உங்கள் காயம் பற்றி உங்கள் மருத்துவர் உறுதிப்படுத்த முடியும்."])
    ai._chat = script
    ask(c, "என் காயம் குணமாகி வருகிறதா?")
    assert len(script.calls) == 1


# --------------------------------------------------------------------------- personality and plain language
def test_prompt_sets_a_warm_patient_first_voice_with_honest_limits(env):
    app, rec = env
    c, _ = patient(app)
    ask(c, "What is 1.11 cm²?")
    s = rec.system
    for phrase in ("friendly, caring healthcare companion", "elderly", "Never judgmental, never frightening",
                   "must never hide a concerning observation", "I couldn't confirm the actual size of your wound",
                   "I couldn't clearly identify the wound's edges", "I need confirmed measurements from both photos",
                   "square centimetres", "Thank you for updating your wound record", "Well done!",
                   "Whenever you're ready", "No worries. Your photo is safely recorded",
                   "concerns_to_mention", "awaiting review", "Never prescribe", "never a human support agent"):
        assert phrase in s, phrase
    assert "Zelda" not in s


def test_starter_questions_are_patient_friendly_in_all_languages():
    import os
    js = open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "js", "chatbot.js"), encoding="utf-8").read()
    for q in ("Is my wound getting better?", "What does my medical report say?", "என் காயம் குணமாகி வருகிறதா?",
              "నా గాయం మానుతోందా?", "ನನ್ನ ಗಾಯ ವಾಸಿಯಾಗುತ್ತಿದೆಯೇ?", "क्या मेरा घाव ठीक हो रहा है?", 'hi: "hi-IN"'):
        assert q in js
    assert "\\u{1F300}-\\u{1FAFF}" in js        # emoji are not read aloud by the speech voice


def test_recent_ai_warnings_are_concerns_even_when_the_newest_review_is_quiet(env):
    app, rec = env
    c, wid = patient(app)
    s1 = sid_of(upload(c, wid, photo(5.0), "2026-11-01T09:00"))
    s2 = sid_of(upload(c, wid, photo(5.0), "2026-11-05T09:00"))
    with app.app_context():
        from app import db
        db.session.get(Scan, s1).ai_analysis = json.dumps({"red_flags": ["periwound redness"], "infection_risk": "moderate"})
        db.session.get(Scan, s2).ai_analysis = json.dumps({"red_flags": [], "infection_risk": "moderate",
                                                           "patient_summary": "A small pink area."})
        db.session.commit()
    ask(c, "What is my current wound condition?")
    p = progress(rec)
    items = [x["item"] for x in p["concerns_to_mention"]]
    assert "periwound redness" in items and any("rated the infection risk as moderate" in i for i in items)
    assert all("not" in x["source"] for x in p["concerns_to_mention"])          # always labelled as AI / unconfirmed
    assert p["latest_photo"]["ai_description_of_this_photo"] == "A small pink area."
