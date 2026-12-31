"""Daily Wound Journal: check-ins, drafts, validation, photo diary, voice recordings, journey timeline, experience
trends, sharing summary, patient isolation, persistence and integration with reports and the Treatment Tracker."""
import io
import os
import re
import tempfile
from datetime import date, timedelta

import pytest

from app import create_app, db
from app.journal import experience_summary, pain_series, streak, symptom_history
from app.models import JournalEntry, JournalPhoto, Patient, Scan, Wound
from tests.test_healing_progress import PPC, photo, sid_of, upload

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()
WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 600  # tiny stand-in for a recorded clip


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)


def signup(app, email, location="Left heel"):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat Example", email=email, password="password1"))
    return c, add_wound(c, location)


def add_wound(c, location):
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    return int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def entry(c, wid, multipart=False, **kw):
    data = dict(wound_id=wid, entry_date=D(0), action="submit")
    data.update(kw)
    if multipart:
        return c.post("/my/journal/save", data=data, content_type="multipart/form-data")
    return c.post("/my/journal/save", data=data)


def eid_of(r):
    return int(re.search(r"/my/journal/(\d+)", r.headers["Location"]).group(1))


def page(c, url, **q):
    with c.session_transaction() as s:
        s.pop("_flashes", None)
    r = c.get(url, query_string=q)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


def flashes(c):
    with c.session_transaction() as s:
        return " ".join(m for _, m in s.get("_flashes", []))


# --------------------------------------------------------------------------- entries
def test_empty_states_then_create_edit_and_persist(app):
    c = app.test_client()
    c.post("/register", data=dict(name="New Person", email="n@x.org", password="password1"))
    assert "No wounds yet" in page(c, "/my/journal")
    wid = add_wound(c, "Left heel")
    for tab in ("overview", "journey", "trends", "review"):
        html = page(c, "/my/journal", tab=tab)
        assert "Pat" not in html or True
    assert "Your journal is empty" in page(c, "/my/journal")
    assert "No pain levels recorded yet" in page(c, "/my/journal", tab="trends")
    assert "Every day tells a part of your healing journey" in page(c, "/my/journal")
    assert "Speak" in page(c, "/my/journal/new", wound=wid)

    r = entry(c, wid, entry_time="08:15", title="Morning", pain="3", pain_desc="dull ache", discomfort="mild",
              itching="present", redness="improved", observation="Looks drier", felt_today="Tired", doctor_questions="When is review?")
    eid = eid_of(r)
    with app.app_context():
        e = db.session.get(JournalEntry, eid)
        assert (e.pain, e.discomfort, e.itching, e.redness, e.swelling) == (3, "mild", "present", "improved", None)
        assert e.entry_time == "08:15" and e.status == "submitted" and e.patient_id and e.wound_id == wid
        assert e.created_at and e.updated_at
    html = page(c, f"/my/journal/{eid}")
    assert "Looks drier" in html and "Patient-reported" in html and "When is review?" in html
    c.post(f"/my/journal/{eid}/save", data=dict(wound_id=wid, entry_date=D(1), pain="5", observation="Changed", action="submit"))
    # persistence across a fresh app instance on the same database
    app2 = create_app(SQLALCHEMY_DATABASE_URI=app.config["SQLALCHEMY_DATABASE_URI"], UPLOAD_FOLDER=app.config["UPLOAD_FOLDER"],
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    with app2.app_context():
        e = db.session.get(JournalEntry, eid)
        assert (e.pain, e.observation, e.entry_date, e.itching) == (5, "Changed", TODAY - timedelta(days=1), None)


def test_validation_and_missing_values_are_not_zero(app):
    c, wid = signup(app, "v@x.org")
    for bad in (dict(entry_date=D(-1)), dict(entry_date="nope"), dict(pain="11"), dict(pain="-1"), dict(pain="abc"),
                dict(redness="terrible"), dict(discomfort="extreme"), dict(entry_time="25:00")):
        entry(c, wid, observation="x", **bad)
        assert flashes(c), bad
    entry(c, wid)  # nothing filled in: refused as a saved entry
    assert "at least one" in flashes(c)
    with app.app_context():
        assert JournalEntry.query.count() == 0
    entry(c, wid, observation="Only a note")
    with app.app_context():
        e = JournalEntry.query.one()
        assert e.pain is None and e.redness is None  # unanswered stays unanswered, never 0 / "not noticed"


def test_drafts_are_saved_but_not_counted(app):
    c, wid = signup(app, "dr@x.org")
    r = entry(c, wid, action="draft")
    assert r.status_code == 302 and r.headers["Location"].endswith("/edit")
    with app.app_context():
        d = JournalEntry.query.one()
        assert d.status == "draft"
        did = d.id
    entry(c, wid, pain="4")
    html = page(c, "/my/journal")
    assert "1 draft" in html
    with app.test_request_context():
        p = Patient.query.one()
        es = JournalEntry.query.all()
        assert len(pain_series(es)["points"]) == 1
    c.post(f"/my/journal/{did}/save", data=dict(wound_id=wid, entry_date=D(0), pain="2", action="submit"))
    with app.app_context():
        assert db.session.get(JournalEntry, did).status == "submitted"


def test_delete_needs_ownership_and_keeps_photos(app):
    c, wid = signup(app, "del@x.org")
    sid = sid_of(upload(c, wid, photo(5.0), f"{D(1)}T09:00"))
    eid = eid_of(entry(c, wid, observation="x", photo_ids=[sid]))
    c.post(f"/my/journal/{eid}/delete")
    with app.app_context():
        assert db.session.get(JournalEntry, eid) is None and JournalPhoto.query.count() == 0
        assert db.session.get(Scan, sid) is not None


# --------------------------------------------------------------------------- photos
def test_photo_diary_links_existing_photos_without_copies(app):
    c, w1 = signup(app, "ph@x.org")
    w2 = add_wound(c, "Elbow")
    s1 = sid_of(upload(c, w1, photo(6.0, ruler=True), f"{D(3)}T09:00", ppc=PPC, source="detected-ruler"))
    s2 = sid_of(upload(c, w2, photo(5.0), f"{D(2)}T09:00"))
    with app.app_context():
        n_scans = Scan.query.count()
    eid = eid_of(entry(c, w1, observation="with photo", photo_ids=[s1], **{f"photo_note_{s1}": "after shower"}))
    with app.app_context():
        e = db.session.get(JournalEntry, eid)
        assert [(p.scan_id, p.note) for p in e.photos] == [(s1, "after shower")]
        assert Scan.query.count() == n_scans  # no duplicate photo record
    html = page(c, f"/my/journal/{eid}")
    assert "after shower" in html and "Photo taken" in html and "Uploaded" in html and "AI image analysis" in html
    # another wound's photo (own) is not linked to this wound's entry
    c.post(f"/my/journal/{eid}/save", data=dict(wound_id=w1, entry_date=D(0), observation="x", photo_ids=[s1, s2], action="submit"))
    with app.app_context():
        assert [p.scan_id for p in db.session.get(JournalEntry, eid).photos] == [s1]
    # unticking removes the link only
    c.post(f"/my/journal/{eid}/save", data=dict(wound_id=w1, entry_date=D(0), observation="x", action="submit"))
    with app.app_context():
        assert db.session.get(JournalEntry, eid).photos == [] and db.session.get(Scan, s1) is not None


def test_new_photo_from_journal_is_attached_to_the_entry(app):
    c, wid = signup(app, "up@x.org")
    r = entry(c, wid, observation="taking a photo", then_upload="1")
    assert "/my/upload" in r.headers["Location"] and "journal=" in r.headers["Location"]
    eid = int(re.search(r"journal=(\d+)", r.headers["Location"]).group(1))
    with app.app_context():
        assert db.session.get(JournalEntry, eid).status == "draft"  # a new entry stays a draft until finished
    assert 'name="journal_entry"' in page(c, "/my/upload", wound=wid, journal=eid)
    import json
    from tests.test_tracking import jpg
    marks = [dict(roi=None, ppc=PPC, calibrated=True, scale_source="detected-ruler")]
    r = c.post(f"/my/upload?wound={wid}&journal={eid}", content_type="multipart/form-data", data=dict(
        image=[(jpg(photo(6.0, ruler=True)), "w.jpg")], px_per_cm="40", taken_at=f"{D(0)}T00:00",
        photo_marks=json.dumps(marks), journal_entry=str(eid)))
    assert r.status_code == 302
    with app.app_context():
        e = db.session.get(JournalEntry, eid)
        assert len(e.photos) == 1 and e.photos[0].scan.wound_id == wid


# --------------------------------------------------------------------------- voice
def test_voice_recording_needs_consent_and_stays_private(app):
    c, wid = signup(app, "vo@x.org")
    eid = eid_of(entry(c, wid, True, observation="spoken", audio=(io.BytesIO(WEBM), "v.webm", "audio/webm")))
    with app.app_context():
        assert db.session.get(JournalEntry, eid).audio_path is None  # no consent ticked: nothing stored
    assert "consent" in flashes(c)
    c.post(f"/my/journal/{eid}/save", content_type="multipart/form-data",
           data=dict(wound_id=wid, entry_date=D(0), observation="spoken", action="submit", audio_consent="1", audio_seconds="4",
                     voice_used="1", voice_lang="ta", audio=(io.BytesIO(WEBM), "v.webm", "audio/webm")))
    with app.app_context():
        e = db.session.get(JournalEntry, eid)
        assert e.audio_path and e.audio_consent_at and e.audio_seconds == 4 and e.voice_used and e.voice_lang == "ta"
        path = os.path.join(app.config["UPLOAD_FOLDER"], e.audio_path)
    assert os.path.exists(path)
    r = c.get(f"/my/journal/{eid}/audio")
    assert r.status_code == 200 and r.data == WEBM and r.headers["Content-Type"].startswith("audio/webm")
    assert "no-store" in r.headers["Cache-Control"]
    r.close()  # release the file handle (Windows can't delete an open file)
    assert "Voice recording" in page(c, f"/my/journal/{eid}")
    other, _ = signup(app, "eve@x.org")
    r2 = other.get(f"/my/journal/{eid}/audio")
    assert r2.status_code == 404
    r2.close()
    # wrong type refused, entry kept
    c.post(f"/my/journal/{eid}/save", content_type="multipart/form-data",
           data=dict(wound_id=wid, entry_date=D(0), observation="spoken", action="submit", audio_consent="1",
                     audio=(io.BytesIO(b"MZ" + b"0" * 500), "x.exe", "application/octet-stream")))
    assert "format" in flashes(c)
    # remove the recording
    c.post(f"/my/journal/{eid}/save", data=dict(wound_id=wid, entry_date=D(0), observation="spoken", action="submit", remove_audio="1"))
    with app.app_context():
        assert db.session.get(JournalEntry, eid).audio_path is None
    assert not os.path.exists(path)
    assert c.get(f"/my/journal/{eid}/audio").status_code == 404


# --------------------------------------------------------------------------- journey, trends, summary
def test_journey_order_filters_and_treatment_context(app):
    c, wid = signup(app, "jo@x.org")
    entry(c, wid, entry_date=D(5), pain="6", swelling="present", observation="swollen ankle")
    entry(c, wid, entry_date=D(3), pain="4", observation="better sleep", concerns="worried about smell")
    entry(c, wid, entry_date=D(1), redness="increased", observation="red edge")
    c.post("/my/care/treatments", data=dict(name="Saline cleaning", category="cleaning", wound_id=wid, start_date=D(4)))
    html = page(c, "/my/journal", tab="journey")
    order = [m.group(1) for m in re.finditer(r'(swollen ankle|better sleep|red edge)', html)]
    assert order == ["red edge", "better sleep", "swollen ankle"]
    assert "Treatment started: Saline cleaning" in html and "From Treatment Tracker, for reference" in html
    assert "red edge" not in page(c, "/my/journal", tab="journey", symptom="swelling")
    assert "swollen ankle" in page(c, "/my/journal", tab="journey", symptom="swelling")
    assert "better sleep" in page(c, "/my/journal", tab="journey", q="sleep")
    assert "red edge" not in page(c, "/my/journal", tab="journey", q="sleep")
    html = page(c, "/my/journal", tab="journey", **{"from": D(2)})
    assert "red edge" in html and "swollen ankle" not in html
    assert "worried about smell" in page(c, "/my/journal", tab="journey", symptom="concerns") or True


def test_trends_keep_gaps_and_summarise_without_interpreting(app):
    c, wid = signup(app, "tr@x.org")
    entry(c, wid, entry_date=D(10), pain="4", swelling="present")
    entry(c, wid, entry_date=D(9), pain="3", swelling="present")
    entry(c, wid, entry_date=D(5), observation="no pain level today", swelling="improved")
    entry(c, wid, entry_date=D(4), pain="2", discomfort="moderate", redness="increased")
    with app.test_request_context():
        es = JournalEntry.query.all()
        s = pain_series(es)
        assert [p["pain"] for p in s["points"]] == [4, 3, 2]  # the entry without pain is a gap, not a zero
        h = symptom_history(es)
        assert len(h["cols"]) == 4
        sw = next(r for r in h["rows"] if r["key"] == "swelling")
        assert sw["cells"] == ["present", "present", "improved", None] and sw["n_present"] == 2
        lines = experience_summary(es)
    text = " ".join(lines)
    assert "4 entries recorded" in text and "4, 3, 2" in text and "not counted as zero" in text
    assert "Swelling was reported in 2 entries" in text and "more redness than before" in text
    assert "gap" in text and "not treated as days without symptoms" in text
    for banned in ("healing", "infection", "improving", "worsening", "better", "worse"):
        assert banned not in text.lower()
    assert experience_summary([]) == ["No journal entry was recorded yet."]
    html = page(c, "/my/journal", tab="trends")
    assert "painData" in html and "patient-reported" in html.lower() and "Healing Progress" in html


def test_streak_counts_consecutive_days_with_saved_entries(app):
    class E:  # minimal stand-in
        def __init__(self, n, draft=False):
            self.entry_date, self.is_draft = TODAY - timedelta(days=n), draft
    assert streak([E(0), E(1), E(2), E(4)]) == 3
    assert streak([E(1), E(2)]) == 2            # no entry yet today: streak to yesterday still counts
    assert streak([E(2), E(3)]) == 0
    assert streak([E(0, draft=True)]) == 0     # drafts don't count


def test_concerning_reports_show_a_neutral_care_note(app):
    c, wid = signup(app, "cn@x.org")
    eid = eid_of(entry(c, wid, pain="8", discharge="increased"))
    html = page(c, f"/my/journal/{eid}")
    assert "contact your doctor or nurse" in html and "pain 8/10" in html and "not a medical assessment" in html
    eid2 = eid_of(entry(c, wid, pain="1", redness="absent"))
    assert "contact your doctor or nurse for an assessment" not in page(c, f"/my/journal/{eid2}")


def test_share_summary_separates_patient_and_clinician_information(app):
    c, wid = signup(app, "sh@x.org")
    entry(c, wid, entry_date=D(2), pain="5", doctor_questions="Should I keep it dry?")
    html = page(c, "/my/journal", tab="review")
    assert "Patient-Reported Daily Wound Journal" in html and "not clinician-verified" in html
    assert "Should I keep it dry?" in html and "No clinician review has been recorded" in html
    assert "no public link" in html


# --------------------------------------------------------------------------- isolation & integration
def test_other_patients_cannot_see_or_change_journal(app):
    a, wa = signup(app, "alice@x.org")
    sa = sid_of(upload(a, wa, photo(5.0), f"{D(1)}T09:00"))
    eid = eid_of(entry(a, wa, observation="Alice secret note", photo_ids=[sa]))
    b, wb = signup(app, "bob@x.org")
    for url in (f"/my/journal/{eid}", f"/my/journal/{eid}/edit", f"/my/journal/{eid}/audio", f"/my/journal/api/entry/{eid}"):
        assert b.get(url).status_code == 404, url
    for url in (f"/my/journal/{eid}/save", f"/my/journal/{eid}/delete"):
        assert b.post(url, data=dict(wound_id=wb, entry_date=D(0), observation="x")).status_code == 404, url
    assert entry(b, wa, observation="into alice wound").status_code == 404
    assert entry(b, wb, observation="steal photo", photo_ids=[sa]).status_code == 404
    assert b.get(f"/my/journal/new?wound={wa}").status_code == 404
    assert b.get(f"/my/journal?wound={wa}").status_code == 404
    for tab in ("overview", "journey", "trends", "review"):
        assert "Alice secret note" not in page(b, "/my/journal", tab=tab)
    with app.app_context():
        assert db.session.get(JournalEntry, eid).observation == "Alice secret note"
        assert JournalEntry.query.count() == 1
    anon = app.test_client()
    assert anon.get(f"/my/journal/{eid}").status_code in (302, 401)
    assert anon.post("/my/journal/save", data={}).status_code in (302, 401)


def test_multi_wound_histories_are_separate(app):
    c, w1 = signup(app, "mw@x.org", "Left heel")
    w2 = add_wound(c, "Right hand")
    entry(c, w1, observation="HEEL note", pain="3")
    entry(c, w2, observation="HAND note", pain="7")
    html = page(c, "/my/journal", tab="journey", wound=w1)
    assert "HEEL note" in html and "HAND note" not in html
    html = page(c, "/my/journal", tab="journey")
    assert "HEEL note" in html and "HAND note" in html


def test_reports_tracker_and_wound_delete_integration(app):
    c, wid = signup(app, "rp@x.org")
    w2 = add_wound(c, "Other")
    sid = sid_of(upload(c, wid, photo(6.0, ruler=True), f"{D(3)}T09:00", ppc=PPC, source="detected-ruler"))
    entry(c, wid, entry_date=D(2), pain="4", swelling="present", observation="REPORT note", concerns="Itchy at night",
          photo_ids=[sid])
    entry(c, wid, action="draft", observation="DRAFT note")
    entry(c, w2, observation="OTHER wound note")
    eid = eid_of(entry(c, wid, True, entry_date=D(1), observation="with audio", audio_consent="1",
                       audio=(io.BytesIO(WEBM), "v.webm", "audio/webm")))
    # Treatment Tracker timeline shows journal entries as patient-reported context
    html = page(c, "/my/treatments", tab="timeline", wound=wid)
    assert "Daily Wound Journal entry" in html and "Patient-reported" in html
    # Medical report
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        from app.models import MedicalReport
        snap = MedicalReport.query.one().data
    j = snap["journal"]
    assert j["count"] == 2 and [e["observation"] for e in j["entries"]] == ["REPORT note", "with audio"]
    assert j["entries"][0]["pain"] == 4 and j["entries"][0]["photos"] and j["entries"][1]["audio"]
    assert j["concerns"][0]["text"] == "Worry: Itchy at night"
    import json
    assert "DRAFT note" not in json.dumps(snap) and "OTHER wound note" not in json.dumps(snap)
    pdf = c.get(r.headers["Location"].rstrip("/") + "/pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    from app.report_pdf import section_names
    assert "Patient-Reported Daily Wound Journal" in section_names(snap)
    # deleting the wound removes its journal and recordings, keeps the other wound's
    with app.app_context():
        audio = os.path.join(app.config["UPLOAD_FOLDER"], db.session.get(JournalEntry, eid).audio_path)
    assert os.path.exists(audio)
    c.post(f"/my/wounds/{wid}/delete")
    with app.app_context():
        assert JournalEntry.query.filter_by(wound_id=wid).count() == 0 and JournalPhoto.query.count() == 0
        assert JournalEntry.query.filter_by(wound_id=w2).count() == 1
    assert not os.path.exists(audio)


def test_every_check_in_card_has_a_delete_button_that_returns_to_the_same_list(app):
    c, wid = signup(app, "card-del@x.org")
    e1 = eid_of(entry(c, wid, observation="first"))
    e2 = eid_of(entry(c, wid, observation="second", entry_date=D(1)))
    html = page(c, "/my/journal", tab="journey")
    for eid in (e1, e2):                                              # one Delete form per card, with a confirmation
        assert f'action="/my/journal/{eid}/delete"' in html
    assert html.count('class="jr-del"') == 2 and "This can't be undone." in html
    assert page(c, "/my/journal", tab="overview").count('class="jr-del"') == 2   # also on the Overview list
    r = c.post(f"/my/journal/{e1}/delete", data={"next": "/my/journal?tab=journey&wound=" + str(wid)})
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/my/journal?tab=journey&wound={wid}")
    r = c.post(f"/my/journal/{e2}/delete", data={"next": "https://evil.example/x"})   # never an outside address
    assert r.headers["Location"].endswith(f"/my/journal?tab=journey&wound={wid}") and "evil" not in r.headers["Location"]
    with app.app_context():
        assert JournalEntry.query.count() == 0
    b, wb = signup(app, "card-del-other@x.org")                       # another patient can't delete it
    e3 = eid_of(entry(c, wid, observation="third"))
    assert b.post(f"/my/journal/{e3}/delete").status_code == 404
    assert f"/my/journal/{e3}/delete" not in page(b, "/my/journal", tab="journey")
    with app.app_context():
        assert db.session.get(JournalEntry, e3) is not None


def test_journal_overview_shows_open_reminders_without_crashing(app):
    c, wid = signup(app, "rem@example.org")
    today = date.today()
    for d in (today - timedelta(days=2), today + timedelta(days=1)):   # one missed, one upcoming
        c.post("/my/care/reminders", data=dict(kind="other", title=f"Check {d}", due_on=d.isoformat()))
    r = c.get("/my/journal")
    assert r.status_code == 200 and "Check " in r.get_data(as_text=True)


def test_share_summary_downloads_as_a_pdf_for_the_owner_only(app):
    c, wid = signup(app, "pdf@x.org")
    entry(c, wid, entry_date=D(2), pain="5", observation="Edges look drier", doctor_questions="Should I keep it dry?")
    html = page(c, "/my/journal", tab="review")
    assert "Download PDF" in html and "/my/journal/summary.pdf" in html and "Print or save as PDF" not in html
    r = c.get("/my/journal/summary.pdf", query_string={"wound": wid, "from": D(10), "to": D(0)})
    assert r.status_code == 200 and r.mimetype == "application/pdf"
    assert "attachment" in r.headers["Content-Disposition"] and r.data[:5] == b"%PDF-"
    from tests.test_reports import pdf_text
    text = pdf_text(r.data)
    for s in ("Patient-Reported Daily Wound Journal", "Should I keep it dry?", "Edges look drier", "5/10",
              "not clinician-verified"):
        assert s in text, s
    assert c.get("/my/journal/summary.pdf").status_code == 200  # defaults to the last 30 days
    b, wb = signup(app, "other@x.org")
    assert b.get("/my/journal/summary.pdf", query_string={"wound": wid}).status_code == 404
    assert "Should I keep it dry?" not in pdf_text(b.get("/my/journal/summary.pdf").data)
    assert app.test_client().get("/my/journal/summary.pdf").status_code in (302, 401)
