"""Medicine & Treatment History: Treatment Tracker -> Medical Reports -> chat assistant.

Covers the 12-step workflow: adding medicines, treatments and dressing changes; the new report section (and that
older reports keep their layout); the chat context built from those records; updates staying in sync; the empty
case; patient isolation; and the medication-safety check that stops invented prescriptions.
The OpenRouter call is replaced by a recorder (tests/test_chat.py), so no network is used.
"""
import json
import re
from datetime import date, timedelta

import pytest

from app import ai, db
from app.chat import MED_FALLBACK, unsafe_medication_advice
from app.models import Medication, MedicalReport, ScaffoldTreatment, Treatment
from tests.test_chat import ask, env, patient  # noqa: F401  (fixture + helpers)

TODAY = date.today()
D = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa: E731


def add_med(c, **kw):
    data = dict(name="Cefalexin", dosage="500 mg", frequency="four times a day", route="Oral", start_date=D(-10),
                end_date=D(4), prescriber="Dr Meera", instructions="Take after food", category="antibiotic",
                adherence="as_prescribed")
    data.update(kw)
    return c.post("/my/care/medications", data=data)


def add_treatment(c, wid, **kw):
    data = dict(name="Saline cleansing", category="cleaning", wound_id=wid, start_date=D(-12), frequency="every 2 days",
                instructions="Clean gently with saline, pat dry, cover with a foam dressing", clinician="Nurse Anu")
    data.update(kw)
    return c.post("/my/care/treatments", data=data)


def add_dressing(c, wid, **kw):
    data = dict(wound_id=wid, applied_on=D(-2), event="change", dressing_type="Foam dressing", performed_by="Nurse",
                observations="Less fluid on the dressing", next_due=D(1))
    data.update(kw)
    return c.post("/my/care/dressings", data=data)


def generate(c, app, wid):
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        r = MedicalReport.query.filter_by(wound_id=wid).order_by(MedicalReport.id.desc()).first()
        return r.id, r.data


def story_text(app, snap):
    """All text the PDF would print, read from the report's flowables (no PDF text extractor needed)."""
    from reportlab.platypus import Paragraph, Table

    from app import report_pdf as rp

    with app.app_context():
        rp.F, rp.FB, rp.FI = rp._fonts()
    rp.S = rp._styles()
    out = []

    def walk(x):
        if isinstance(x, Paragraph):
            out.append(re.sub(r"<[^>]+>", " ", x.text))
        elif isinstance(x, Table):
            for row in x._cellvalues:
                for cell in row:
                    for f in (cell if isinstance(cell, (list, tuple)) else [cell]):
                        walk(f)
        elif isinstance(getattr(x, "_content", None), (list, tuple)):  # KeepTogether wraps its flowables
            walk(x._content)
        elif isinstance(x, (list, tuple)):
            for f in x:
                walk(f)

    walk(rp._story(snap, {"status": "unreviewed"}))
    return re.sub(r"\s+", " ", " ".join(out)).replace("&amp;", "&")


@pytest.fixture
def setup(env):
    app, rec = env
    c, wid = patient(app)
    return app, rec, c, wid


# --------------------------------------------------------------------------- 1-5: records -> report
def test_records_flow_into_the_new_report_section(setup):
    app, rec, c, wid = setup
    assert add_med(c, wound_id=wid).status_code == 302                                         # 1
    add_med(c, name="Paracetamol", dosage="650 mg", frequency="when needed for pain", category="pain",
            start_date=D(-20), end_date=D(-15), adherence="", route="")
    c.post("/my/care/medications/2/stop", data=dict(end_date=D(-15), reason="discontinued"))
    assert add_treatment(c, wid).status_code == 302                                            # 2
    assert add_dressing(c, wid).status_code == 302                                             # 3
    rid, snap = generate(c, app, wid)                                                          # 4
    mt = snap["med_treatment"]                                                                 # 5
    cef = next(m for m in mt["medications"] if m["name"] == "Cefalexin")
    assert (cef["dosage"], cef["frequency"], cef["category"], cef["status"], cef["adherence"], cef["prescriber"]) == \
        ("500 mg", "four times a day", "Antibiotic", "Active", "Taking it as prescribed", "Dr Meera")
    assert cef["source"] == "Patient-reported" and not cef["verified"]
    para = next(m for m in mt["medications"] if m["name"] == "Paracetamol")
    assert para["status"] == "Discontinued" and para["adherence"] is None
    tr = mt["treatments"][0]
    assert (tr["name"], tr["type"], tr["frequency"], tr["status"]) == ("Saline cleansing", "Wound cleaning", "every 2 days", "Active")
    assert "foam dressing" in tr["instructions"] and tr["source"].startswith("Patient-reported")
    dr = mt["dressings"][0]
    assert (dr["date"], dr["dressing"], dr["observations"]) == (D(-2), "Foam dressing", "Less fluid on the dressing")
    dates = [e["date"] for e in mt["timeline"]]
    assert dates == sorted(dates) and {e["kind"] for e in mt["timeline"]} == {"Medication", "Treatment", "Dressing change"}
    assert any("Current recorded medications: Cefalexin (500 mg, four times a day)" in x for x in mt["summary"])
    assert any("Paracetamol (discontinued)" in x for x in mt["summary"])
    assert "No prescription verified by a clinician (all medicines are patient-reported)" in mt["missing"]
    assert mt["ai_guidance"].startswith("None.")
    text = story_text(app, snap)
    from app.report_pdf import section_names
    assert "Medicine & Treatment History" in text
    assert "Medication" not in section_names(snap) and "Treatment history" not in section_names(snap)
    for s in ("Cefalexin", "500 mg", "four times a day", "Discontinued", "Saline cleansing", "every 2 days", "Foam dressing",
              "C. Treatment timeline", "AI-generated educational guidance", "Patient-reported", "Take after food"):
        assert s in text, s
    assert c.get(f"/my/reports/{rid}/pdf").data.startswith(b"%PDF")
    page = c.get(f"/my/reports/{rid}").get_data(as_text=True)
    assert 'id="rvMedTreat"' in page and "Cefalexin (500 mg, four times a day)" in page


def test_verified_prescription_and_clinician_review_are_labelled_by_source(setup):
    app, rec, c, wid = setup
    add_med(c)
    rid, _ = generate(c, app, wid)
    with app.app_context():
        pid = db.session.get(MedicalReport, rid).patient_id
        db.session.add(Medication(patient_id=pid, name="Mupirocin 2% ointment", dosage="thin layer", frequency="three times a day",
                                  source="prescribed", verified_by=1, start_date=TODAY - timedelta(days=1), wound_id=wid))
        r = db.session.get(MedicalReport, rid)
        r.review_status, r.reviewer_name, r.review_comments = "reviewed", "Dr Rao", "Continue saline cleansing; review in 1 week."
        r.reviewed_at = r.created_at
        db.session.commit()
    _, snap = generate(c, app, wid)
    mt = snap["med_treatment"]
    mup = next(m for m in mt["medications"] if m["name"].startswith("Mupirocin"))
    assert mup["verified"] and mup["source"] == "Prescribed (verified by a clinician)"
    assert mt["recommendations"][0]["text"] == "Continue saline cleansing; review in 1 week."
    assert any(e["kind"] == "Clinician review" and e["source"] == "Clinician-reviewed recommendation" for e in mt["timeline"])
    assert "No prescription verified by a clinician (all medicines are patient-reported)" not in mt["missing"]
    text = story_text(app, snap)
    assert "Clinician-reviewed recommendations" in text and "Dr Rao" in text


def test_long_medication_lists_split_across_pages(setup):
    app, rec, c, wid = setup
    for i in range(45):
        add_med(c, name=f"Medicine {i:02d}", start_date=D(-i - 1), end_date="")
    rid, snap = generate(c, app, wid)
    assert len(snap["med_treatment"]["medications"]) == 45
    with app.app_context():
        from app.reports import report_file
        data = open(report_file(db.session.get(MedicalReport, rid)), "rb").read()
    assert data.startswith(b"%PDF") and len(re.findall(rb"/Type\s*/Page(?!s)", data)) >= 4   # the table ran onto more pages


def test_older_reports_keep_their_original_layout(setup):
    app, rec, c, wid = setup
    add_med(c)
    rid, snap = generate(c, app, wid)
    old = dict(snap)
    old.pop("med_treatment")                      # what a report generated before this change contains
    text = story_text(app, old)
    assert "Medicine & Treatment History" not in text and "Verified prescriptions" in text and "Treatment history" in text
    from app.report_pdf import section_names
    assert "Medication" in section_names(old) and "Medicine & Treatment History" in section_names(snap)


# --------------------------------------------------------------------------- 6-8: chat explains the records
def test_chat_receives_medicines_treatments_and_the_report_section(setup):
    app, rec, c, wid = setup
    add_med(c, wound_id=wid)
    add_treatment(c, wid)
    add_dressing(c, wid)
    generate(c, app, wid)
    ask(c, "Which medicine am I currently using?")                                            # 6
    med = rec.context["medications"][0]
    assert (med["name"], med["dosage"], med["frequency"], med["status"], med["type"]) == \
        ("Cefalexin", "500 mg", "four times a day", "Active", "Antibiotic")
    assert med["how_the_patient_says_they_take_it"] == "Taking it as prescribed" and "not verified" in med["source"]
    ask(c, "Can you explain my treatment history and dressing schedule?")                     # 7
    w = rec.context["wounds"][0]
    t = w["treatments"][0]
    assert t["how_often"] == "every 2 days" and "foam dressing" in t["care_instructions"] and "not clinician-verified" in t["source"]
    assert w["treatment_and_dressing_log"][0]["next_dressing_date_saved"] == D(1)
    ask(c, "What medicines are mentioned in my latest medical report?")                       # 8
    mth = rec.context["medical_reports"][0]["contents"]["medicine_and_treatment_history"]
    assert mth["medications"][0]["name"] == "Cefalexin" and mth["treatments"][0]["frequency"] == "every 2 days"
    assert mth["ai_generated_guidance_in_report"].startswith("None.")
    s = rec.system
    assert "MEDICINES AND TREATMENTS" in s and "exactly as recorded" in s and "check with your doctor or pharmacist" in s


@pytest.mark.parametrize("q", ["Which medicine am I currently using?", "What treatment am I receiving?",
                               "What is my dressing schedule?", "What medicines are mentioned in my report?",
                               "Can you explain my treatment?", "Have I completed my treatment?",
                               "What did my doctor recommend?"])
def test_treatment_questions_bring_in_medicines_and_treatments(setup, q):
    app, rec, c, wid = setup
    add_med(c)
    add_treatment(c, wid)
    ask(c, q)
    ctx = rec.context
    assert "medications" in ctx or "treatments" in ctx["wounds"][0], q


# --------------------------------------------------------------------------- 9: updates stay in sync, no duplicates
def test_updates_reach_the_chat_and_new_reports_and_duplicates_are_refused(setup):
    app, rec, c, wid = setup
    add_med(c)
    add_med(c)                                           # same form sent twice
    add_treatment(c, wid)
    add_treatment(c, wid)
    add_dressing(c, wid)
    add_dressing(c, wid)
    with app.app_context():
        assert Medication.query.count() == 1 and Treatment.query.count() == 1 and ScaffoldTreatment.query.count() == 1
        mid = Medication.query.one().id
    _, first = generate(c, app, wid)
    c.post(f"/my/care/medications/{mid}", data=dict(name="Cefalexin", dosage="250 mg", frequency="twice a day",
                                                   start_date=D(-10), end_date=D(4), category="antibiotic", adherence="some_missed"))
    ask(c, "Which medicine am I taking?")
    med = rec.context["medications"][0]
    assert (med["dosage"], med["frequency"], med["how_the_patient_says_they_take_it"]) == ("250 mg", "twice a day", "Missed some doses")
    _, second = generate(c, app, wid)
    assert second["med_treatment"]["medications"][0]["dosage"] == "250 mg"
    assert first["med_treatment"]["medications"][0]["dosage"] == "500 mg"     # the earlier report is unchanged
    add_med(c, start_date=D(-1))                         # a genuinely new course (different start) is kept
    with app.app_context():
        assert Medication.query.count() == 2


def test_new_fields_are_validated_on_the_server(setup):
    app, rec, c, wid = setup
    add_med(c, category="miracle", adherence="sometimes")
    with app.app_context():
        assert Medication.query.count() == 0
    add_med(c)
    c.post("/my/care/medications/1/stop", data=dict(end_date=D(0), reason="whatever"))
    with app.app_context():
        assert Medication.query.one().stop_reason is None


# --------------------------------------------------------------------------- 10: nothing recorded
def test_patient_without_records_gets_the_empty_message(setup):
    app, rec, c, wid = setup
    _, snap = generate(c, app, wid)
    mt = snap["med_treatment"]
    assert mt["empty"] and mt["summary"] == ["No medication or treatment records have been added yet."]
    assert "No medication or treatment records have been added yet." in story_text(app, snap)
    ask(c, "What medicine am I taking?")
    assert rec.context["medications"] == "no medicines recorded"
    assert "I couldn't find any medicine details in your records yet" in rec.system


# --------------------------------------------------------------------------- 11: isolation
def test_other_patients_medicines_and_treatments_never_appear(setup):
    app, rec, c, wid = setup
    add_med(c, name="Linezolid", wound_id=wid)
    add_treatment(c, wid, name="Negative pressure therapy")
    rid, _ = generate(c, app, wid)
    b, wb = patient(app, name="Other Person", email="other@example.org", location="Right arm")
    ask(b, "Which medicine am I taking and what treatment am I receiving? What does my report say?")
    blob = json.dumps(rec.context)
    assert "Linezolid" not in blob and "Negative pressure" not in blob
    assert rec.context["medications"] == "no medicines recorded"
    assert b.get(f"/my/reports/{rid}").status_code == 404
    assert b.post("/my/care/medications/1", data=dict(name="X")).status_code == 404
    assert b.post("/my/care/medications/1/stop", data=dict(end_date=D(0))).status_code == 404
    _, snap_b = generate(b, app, wb)
    assert snap_b["med_treatment"]["empty"]


# --------------------------------------------------------------------------- 12: never invents prescriptions
class Script:
    def __init__(self, rec, replies):
        self.rec, self.replies, self.calls = rec, list(replies), []

    def __call__(self, messages, **kw):
        self.calls.append(messages)
        self.rec.calls.append(messages)
        return (self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]), "test/model"


def test_invented_medicine_is_rewritten_then_replaced_by_the_safe_fallback(setup):
    app, rec, c, wid = setup
    add_med(c)
    script = Script(rec, ["You could also take amoxicillin 500 mg three times a day.",
                          "Try ibuprofen 400 mg for the pain."])
    ai._chat = script
    d = ask(c, "My wound hurts, what medicine should I take?").get_json()
    assert len(script.calls) == 2 and "never tell the patient to start" in script.calls[1][0]["content"]
    assert d["assistant_message"]["content"] == MED_FALLBACK["en"]


def test_recorded_medicine_explained_exactly_is_kept(setup):
    app, rec, c, wid = setup
    add_med(c)
    good = ("Of course! ❤️ Let me explain your recorded medication details.\n\nYour records currently show:\n"
            "- **Cefalexin**: 500 mg, four times a day. Take after food.\n\nPlease follow the instructions given by your "
            "healthcare professional. If anything is unclear, check with your doctor or pharmacist.")
    script = Script(rec, [good])
    ai._chat = script
    d = ask(c, "What medicine am I taking?").get_json()
    assert len(script.calls) == 1 and d["assistant_message"]["content"] == good


@pytest.mark.parametrize("text,unsafe", [
    ("Your records show Cefalexin, 500 mg, four times a day.", False),
    ("You could take amoxicillin for this.", True),
    ("Take 400 mg of it twice daily.", True),
    ("Start taking antibiotics now.", True),
    ("Please don't stop taking your medicine without talking to your doctor.", False),
    ("Only your doctor can decide whether you need antibiotics.", False),
    ("Apply some antibiotic cream twice a day.", True),
    ("Keep the dressing clean and dry, and wash your hands first.", False),
])
def test_medication_safety_detector(text, unsafe):
    ctx = {"medications": [{"name": "Cefalexin", "dosage": "500 mg", "frequency": "four times a day"}]}
    assert bool(unsafe_medication_advice(text, ctx)) is unsafe


def test_medicine_stopped_early_today_is_listed_as_previous_not_active(setup):
    app, rec, c, wid = setup
    add_med(c)
    c.post("/my/care/medications/1/stop", data=dict(end_date=D(0), reason="discontinued"))
    html = c.get("/my/treatments?tab=medications").get_data(as_text=True)
    prev = html.split("Previous medicines", 1)
    assert len(prev) == 2 and "Cefalexin" in prev[1] and "Stopped early" in prev[1]
    assert "Active (within saved dates)" not in html
    with app.app_context():
        m = db.session.get(Medication, 1)
        assert m.course_status()[1] == "Discontinued" and m.status()[0] == "ended"
