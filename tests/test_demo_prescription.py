"""Demo prescription: a synthetic, clearly labelled sample kept apart from real medication records.

Covers storing it (patient-owned, no duplicates), the Treatment Tracker card, the chat context (real prescription
status first, the demo under its own label), the safety fallback still showing the demo, the separate PDF section,
older reports, removal and patient isolation. The OpenRouter call is replaced by a recorder (tests/test_chat.py).
"""
import json
from datetime import date, timedelta

import pytest

from app import ai, db
from app.demo_rx import (DEMO_ITEMS, DEMO_LABEL, REPORT_TITLE, RX3_NOTE, RX3_ROWS, RX3_TITLE, RX_DISCLAIMER, RX_ITEMS,
                         RX_NOTE)
from app.models import DemoPrescription, Medication, MedicalReport
from app.report_pdf import section_names
from tests.test_chat import ask, env, patient  # noqa: F401  (fixture + helpers)
from tests.test_med_treatment import Script, add_med, generate, setup, story_text  # noqa: F401

TODAY = date.today()


def add_demo(c, wid=None):
    return c.post("/my/care/demo-prescription", data={"wound_id": wid} if wid else {})


def demo_mode(c, on=True):
    assert c.post("/my/settings/prefs", json={"demo_mode": on}).status_code == 200


@pytest.fixture
def demo(setup):
    """The same patient with Demo Mode switched on (it is off by default)."""
    demo_mode(setup[2])
    return setup


def test_demo_is_stored_for_the_patient_and_shown_with_its_label(demo):
    app, rec, c, wid = demo
    html = c.get("/my/treatments?tab=medications").get_data(as_text=True)
    assert "Add demo prescription" in html and DEMO_LABEL in html
    assert add_demo(c, wid).status_code == 302
    assert add_demo(c, wid).status_code == 302                       # second click: not duplicated
    with app.app_context():
        rows = DemoPrescription.query.all()
        assert len(rows) == 1 and rows[0].wound_id == wid and rows[0].item_list == DEMO_ITEMS
        assert Medication.query.count() == 0                         # never stored as a medicine
    html = c.get(f"/my/treatments?tab=medications&wound={wid}").get_data(as_text=True)
    assert "Demo Item A (fictional wound gel)" in html and "None – fictional item" in html and "Remove demo" in html


def test_demo_items_are_fictional_with_no_doses():
    from app.chat import KNOWN_DRUGS, _DOSE

    blob = json.dumps(DEMO_ITEMS).lower()
    assert not any(d in blob for d in KNOWN_DRUGS) and not _DOSE.search(blob)
    assert all(i["dose"] == "None – fictional item" and "fictional" in i["item"] for i in DEMO_ITEMS)


def test_chat_gets_real_prescription_status_and_the_demo_separately(demo):
    app, rec, c, wid = demo
    add_med(c, name="Paracetamol", dosage="650 mg")                 # patient-reported, not a prescription
    add_demo(c, wid)
    for q in ("Show my prescription.", "What medicines are included in my treatment?", "Do I have a prescription?",
              "Can you explain my treatment?", "Explain the demo prescription"):
        ask(c, q)
        ctx = rec.context
        assert ctx["prescription_status"].startswith("no real prescription"), q
        demo = ctx["demo_prescription"][0]
        assert demo["label"] == DEMO_LABEL and demo["is_real_prescription"] is False and demo["items"] == DEMO_ITEMS
        assert [m["name"] for m in ctx["medications"]] == ["Paracetamol"]   # demo never listed as a medicine
    s = rec.system
    assert "DEMO PRESCRIPTION\n" in s and "DEMO PRESCRIPTION – NOT A REAL PRESCRIPTION" in s and "Never refuse to show it" in s


def test_verified_prescription_is_reported_as_real_and_demo_stays_apart(demo):
    app, rec, c, wid = demo
    add_demo(c)
    with app.app_context():
        pid = DemoPrescription.query.first().patient_id
        db.session.add(Medication(patient_id=pid, name="Mupirocin 2% ointment", dosage="thin layer", source="prescribed",
                                  verified_by=1, start_date=TODAY - timedelta(days=1), wound_id=wid))
        db.session.commit()
    ask(c, "Do I have a prescription?")
    assert rec.context["prescription_status"] == "real prescription recorded and verified by a clinician: Mupirocin 2% ointment"
    assert rec.context["demo_prescription"][0]["wound"] == "not linked to a wound"


def test_no_demo_says_so(demo):
    app, rec, c, wid = demo
    ask(c, "Show my demo prescription")
    assert rec.context["demo_prescription"].startswith("none added")


def test_safety_fallback_still_shows_the_demo_instead_of_a_bare_refusal(demo):
    app, rec, c, wid = demo
    add_demo(c, wid)
    ai._chat = Script(rec, ["Take amoxicillin 500 mg.", "Take ibuprofen 400 mg."])
    text = ask(c, "Show my prescription").get_json()["assistant_message"]["content"]
    assert DEMO_LABEL in text and "Demo Item A (fictional wound gel)" in text and "no real prescription" in text


def test_report_has_a_separate_labelled_demo_section(demo):
    app, rec, c, wid = demo
    add_med(c, wound_id=wid)
    add_demo(c, wid)
    _, snap = generate(c, app, wid)
    ds = snap["demo_section"]
    names3 = [r["name"] for r in RX3_ROWS]
    assert ds["format"] == 3 and [i["name"] for i in ds["items"]] == names3 and "demo_prescription" not in snap
    assert not any("(sample)" in i[k] for i in ds["items"] for k in ("strength", "dosage", "frequency", "duration"))
    assert all(m["name"] == "Cefalexin" for m in snap["med_treatment"]["medications"])   # not mixed in
    assert not any(n in str(snap["med_treatment"]) for n in names3)
    names = section_names(snap)
    assert names.index(RX3_TITLE) == names.index("Medicine & Treatment History") + 1
    text = story_text(app, snap)
    assert "PRESCRIPTION" in text and RX3_NOTE in text and "Paracetamol" in text and "500 mg" in text
    assert "DEMO PRESCRIPTION" not in text and "(sample)" not in text and RX_DISCLAIMER not in text
    assert text.count("Demo") == 1                                    # one short demo line, not repeated
    assert "General Wound-Care Instructions" in text and "Medicine Name" in text and "Duration" in text
    ask(c, "What does my latest report say about the prescription?")
    sec = rec.context["medical_reports"][0]["contents"]["demo_prescription_section"]
    assert sec["label"] == RX3_NOTE and sec["entries"][0]["name"] == "Paracetamol" and sec["is_real_prescription"] is False
    assert "not prescribed for this patient" in sec["what_it_is"]
    v2 = dict(snap)                                                   # a report made with the previous layout keeps it
    v2["demo_section"] = {"title": REPORT_TITLE, "format": 2, "heading": "DEMO PRESCRIPTION",
                          "items": [{"name": n, "strength": "", "dosage": "", "frequency": "", "duration": ""} for n in RX_ITEMS],
                          "instructions": [], "disclaimer": RX_DISCLAIMER, "note": RX_NOTE}
    t2 = story_text(app, v2)
    assert "DEMO PRESCRIPTION" in t2 and RX_DISCLAIMER in t2 and "Sample Topical Product C" in t2


def test_report_without_demo_says_none_and_older_reports_are_unchanged(demo):
    app, rec, c, wid = demo
    rid, snap = generate(c, app, wid)
    text = story_text(app, snap)
    assert RX3_TITLE in section_names(snap) and RX3_NOTE in text and DEMO_LABEL not in text
    v1 = dict(snap)                                                   # a report made with the earlier guidance layout
    from app.demo_rx import REPORT_DISCLAIMER, REPORT_GUIDANCE
    v1["demo_section"] = {"title": REPORT_TITLE, "disclaimer": REPORT_DISCLAIMER, "purpose": "p", "demo_items": None,
                          "guidance": [{"topic": t, "points": list(x)} for t, x in REPORT_GUIDANCE]}
    t1 = story_text(app, v1)
    assert "Follow-up suggestions" in t1 and REPORT_DISCLAIMER in t1 and "Sample Medication A" not in t1   # kept as it was
    old = dict(snap)                                                  # a report generated before this section existed
    old.pop("demo_section")
    assert not any(n.startswith("Demo Prescription") for n in section_names(old))
    assert "Demo Prescription" not in story_text(app, old)
    old["demo_prescription"] = None                                   # ...or with the earlier demo section
    assert "Demo Prescription" in section_names(old) and "No demo prescription was added" in story_text(app, old)


def test_removal_and_patient_isolation(demo):
    app, rec, c, wid = demo
    add_demo(c, wid)
    with app.app_context():
        did = DemoPrescription.query.first().id
    b, wb = patient(app, name="Other Person", email="other@example.org", location="Right arm")
    assert b.post(f"/my/care/demo-prescription/{did}/remove").status_code == 404
    assert b.post("/my/care/demo-prescription", data={"wound_id": wid}).status_code == 404
    demo_mode(b)
    ask(b, "Show my prescription")
    assert rec.context["demo_prescription"].startswith("none added")      # the other patient's demo is never seen
    _, snap_b = generate(b, app, wb)
    assert snap_b["demo_section"]["format"] == 3 and "Demo Item" not in str(snap_b["demo_section"])
    assert c.post(f"/my/care/demo-prescription/{did}/remove").status_code == 302
    with app.app_context():
        assert DemoPrescription.query.count() == 0


# --------------------------------------------------------------------------- real patient mode (Demo Mode off)
def test_demo_mode_is_off_by_default_and_hides_the_demo_everywhere(setup):
    app, rec, c, wid = setup
    html = c.get("/my/treatments?tab=medications").get_data(as_text=True)
    assert "Add demo prescription" not in html and DEMO_LABEL not in html
    add_demo(c, wid)                                                  # refused while Demo Mode is off
    with app.app_context():
        assert DemoPrescription.query.count() == 0
    ask(c, "Show my prescription")
    assert rec.context["demo_prescription"].startswith("not available: Demo Mode is off")
    assert rec.context["prescription_status"].startswith("no real prescription")
    _, snap = generate(c, app, wid)
    assert "demo_prescription" not in snap and "Demo Item" not in str(snap["demo_section"])
    assert RX3_TITLE in section_names(snap)                             # the section is in every new report
    text = story_text(app, snap)
    assert DEMO_LABEL not in text and RX3_NOTE in text
    assert "No prescription has been recorded." in rec.system


def test_turning_demo_mode_off_hides_an_existing_demo_without_deleting_it(setup):
    app, rec, c, wid = setup
    demo_mode(c)
    add_demo(c, wid)
    c.get("/my/treatments?tab=medications")                          # shows (and clears) the "added" message
    demo_mode(c, False)
    ask(c, "Show my prescription")
    assert "Demo Mode is off" in rec.context["demo_prescription"]
    assert DEMO_LABEL not in c.get(f"/my/treatments?tab=medications&wound={wid}").get_data(as_text=True)
    with app.app_context():
        assert DemoPrescription.query.count() == 1                   # kept; shown again when Demo Mode is on
    demo_mode(c)
    ask(c, "Show my prescription")
    assert rec.context["demo_prescription"][0]["label"] == DEMO_LABEL


def test_demo_placeholders_have_no_medicines_or_doses_and_are_explained_by_the_assistant(setup):
    import re
    from app.chat import KNOWN_DRUGS, _DOSE
    from app.demo_rx import RX_INSTRUCTIONS
    app, rec, c, wid = setup
    text = " ".join(RX_ITEMS + RX_INSTRUCTIONS + [RX_NOTE]).lower()
    assert not any(re.search(rf"\b{d}\b", text) for d in KNOWN_DRUGS)              # no real medicine names
    from app.demo_rx import RX_ROWS
    assert all(r[k].endswith("(sample)") for r in RX_ROWS for k in ("strength", "dosage", "frequency", "duration"))
    _, snap = generate(c, app, wid)
    ask(c, "What does my latest report say about the prescription?")
    sec = rec.context["medical_reports"][0]["contents"]["demo_prescription_section"]
    assert sec["title"] == RX3_TITLE and sec["label"] == RX3_NOTE and sec["general_instructions"] == RX_INSTRUCTIONS
    assert [e["strength"] for e in sec["entries"]] == [r["strength"] for r in RX3_ROWS]
    # The report's medicines are in the assistant's data, so it can read them out, labelled as a demo.
    assert "must not be followed" in sec["what_it_is"] and "Never add, change or round a medicine or dose" in rec.system


def test_assistant_gets_each_wounds_report_prescription_and_answers_from_it(setup):
    import re
    from app.chat import _prescription_page_text, safe_reply  # noqa: F401
    app, rec, c, wid = setup
    r = c.post("/my/profile", data=dict(action="wound", location="Right knee", etiology=""))
    wid2 = int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))
    ask(c, "Show my prescription")
    pages = rec.context["report_prescriptions"]
    assert [p["wound"] for p in pages] == ["Left heel wound", "Right knee wound"]
    assert all("no report with a prescription page yet" in p["status"] for p in pages)       # nothing generated yet
    rid1, _ = generate(c, app, wid)
    ask(c, "What medicines are in my prescription?")
    p1, p2 = rec.context["report_prescriptions"]
    with app.app_context():
        no1 = db.session.get(MedicalReport, rid1).report_no
    assert p1["from_report"] == no1 and p1["page_title"] == RX3_TITLE
    from app.demo_rx import RX3_SETS
    assert p1["medicines"] == RX3_SETS[0]
    assert "status" in p2 and "medicines" not in p2                                           # the other wound has none yet
    rid2, _ = generate(c, app, wid2)
    with app.app_context():
        no2 = db.session.get(MedicalReport, rid2).report_no
    ask(c, "What is the prescription for my right knee wound?")
    ctx = rec.context
    assert "Right knee" in ctx["wound_in_question"]
    p1, p2 = ctx["report_prescriptions"]
    assert p2["from_report"] == no2 != p1["from_report"] == no1
    assert p2["medicines"] == RX3_SETS[1]                                                     # a different list per wound
    assert not {m["name"] for m in p1["medicines"]} & {m["name"] for m in p2["medicines"]}
    rid1b, _ = generate(c, app, wid)                                                          # same wound, new report:
    with app.app_context():                                                                   # same list as before
        assert db.session.get(MedicalReport, rid1b).data["demo_section"]["items"] == RX3_SETS[0]
    assert ctx["prescription_status"].startswith("no real prescription")                    # stays separate from real ones
    assert '"report_prescriptions" holds, wound by wound' in rec.system and "never mix wounds" in rec.system
    # Reading the page out exactly as printed passes the medication-safety check (names and doses are in the record).
    from app.chat import unsafe_medication_advice
    good = ("No real prescription is recorded. The Prescription page in your right knee report lists: Paracetamol, "
            "500 mg, 1 tablet, every 8 hours only if needed for pain, 5 days. This page is a demo and must not be "
            "followed; only your own doctor can prescribe.")
    assert unsafe_medication_advice(good, ctx) == []
    assert unsafe_medication_advice("Take amoxicillin 250 mg twice a day.", ctx)               # invented ones still caught
    text = _prescription_page_text(p2)
    assert "Ibuprofen: 400 mg, 1 tablet" in text and "must not be followed" in text
    # Another patient never sees these wounds or reports.
    from tests.test_chat import patient
    b, wb = patient(app, name="Other Person", email="other2@example.org", location="Left wrist")
    ask(b, "Show my prescription")
    pages_b = rec.context["report_prescriptions"]
    assert [p["wound"] for p in pages_b] == ["Left wrist wound"] and "medicines" not in pages_b[0]


def test_medicine_lists_never_repeat_a_name_and_cover_six_wounds():
    from types import SimpleNamespace as NS
    from app.demo_rx import RX3_SETS, rx3_rows_for
    names = [r["name"] for rows in RX3_SETS for r in rows]
    assert len(names) == len(set(names)) == 24
    wounds = [NS(id=i) for i in (40, 12, 7, 33, 21, 50)]
    p = NS(wounds=wounds)
    lists = [tuple(r["name"] for r in rx3_rows_for(p, w)) for w in wounds]
    assert len(set(lists)) == 6                                       # six wounds, six different lists
    assert rx3_rows_for(p, NS(id=7)) == RX3_SETS[0]                   # oldest wound (lowest id) gets the first list
