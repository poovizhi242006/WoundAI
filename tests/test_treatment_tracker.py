"""Treatment Tracker: treatments, medicines, dressing history, consistency, timeline, correlation, smart summary,
Care Reminders, patient isolation, persistence and report integration. Photos are synthetic (tests/scenes.py)."""
import os
import re
import tempfile
from datetime import date, timedelta

import pytest

from app import create_app, db
from app.models import CareActivity, CareReminder, Medication, Patient, ScaffoldTreatment, Treatment, Wound
from app.treatment import chart_data, dressing_consistency, period, smart_summary, timeline
from tests.test_healing_progress import PPC, photo, sid_of, upload

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # n days ago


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


def add_treatment(c, wid, **kw):
    data = dict(name="Saline cleaning", category="cleaning", wound_id=wid, start_date=D(20))
    data.update(kw)
    return c.post("/my/care/treatments", data=data)


def page(c, **q):
    with c.session_transaction() as s:  # drop pending flash toasts so they can't match page content
        s.pop("_flashes", None)
    r = c.get("/my/treatments", query_string=q)
    assert r.status_code == 200, r.status_code
    return r.get_data(as_text=True)


def flashes(c):
    with c.session_transaction() as s:
        return " ".join(m for _, m in s.get("_flashes", []))


# --------------------------------------------------------------------------- pages
def test_every_tab_renders_empty_and_with_records(app):
    c = app.test_client()
    c.post("/register", data=dict(name="New Person", email="new@x.org", password="password1"))
    assert "No wounds yet" in page(c)
    wid = add_wound(c, "Left heel")
    for tab in ("overview", "treatments", "medications", "dressings", "timeline", "correlation", "summary"):
        page(c, tab=tab)
    add_treatment(c, wid)
    c.post("/my/care/medications", data=dict(name="Amoxicillin", start_date=D(10), end_date=D(-5), wound_id=wid))
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(5), next_due=D(2)))
    for tab in ("overview", "treatments", "medications", "dressings", "timeline", "correlation", "summary"):
        for w in ("all", wid):
            html = page(c, tab=tab, wound=w)
            assert "never recommends" in html
    assert c.get("/my/reminders").status_code == 200


# --------------------------------------------------------------------------- treatments
def test_treatment_create_edit_complete_archive_restore(app):
    c, wid = signup(app, "t@x.org")
    r = add_treatment(c, wid, review_date=D(-7), clinician="Dr Rao", description="Twice daily")
    assert r.status_code == 302 and "#tr-" in r.headers["Location"]
    with app.app_context():
        t = Treatment.query.one()
        assert t.status()[0] == "active" and t.clinician == "Dr Rao" and t.patient_id and t.wound_id == wid
        assert t.created_at and t.updated_at
        tid = t.id
    c.post(f"/my/care/treatments/{tid}", data=dict(name="Saline cleaning", category="cleaning", wound_id=wid,
                                                   start_date=D(20), notes="changed", review_date=D(-7)))
    with app.app_context():
        assert db.session.get(Treatment, tid).notes == "changed"
    # completion in the future or before the start is refused
    c.post(f"/my/care/treatments/{tid}/complete", data=dict(completed_on=D(-1)))
    c.post(f"/my/care/treatments/{tid}/complete", data=dict(completed_on=D(30)))
    with app.app_context():
        assert db.session.get(Treatment, tid).completed_on is None
    c.post(f"/my/care/treatments/{tid}/complete", data=dict(completed_on=D(1)))
    with app.app_context():
        t = db.session.get(Treatment, tid)
        assert t.completed_on == TODAY - timedelta(days=1) and t.status()[0] == "completed"
    assert "Completed" in page(c, tab="treatments", status="completed")
    c.post(f"/my/care/treatments/{tid}/archive")
    with app.app_context():
        assert db.session.get(Treatment, tid).archived  # archived, never deleted
    assert "Saline cleaning" not in page(c, tab="treatments")
    assert "Saline cleaning" in page(c, tab="treatments", status="archived")
    c.post(f"/my/care/treatments/{tid}/archive", data=dict(restore="1"))
    with app.app_context():
        assert not db.session.get(Treatment, tid).archived
        acts = [a.action for a in CareActivity.query.filter_by(kind="treatment").order_by(CareActivity.id)]
    assert acts[0] == "created" and "completed" in acts and "archived" in acts and acts[-1] == "restored"


def test_scheduled_status_and_validation(app):
    c, wid = signup(app, "v@x.org")
    add_treatment(c, wid, name="Later care", start_date=D(-10))
    with app.app_context():
        assert Treatment.query.one().status()[0] == "scheduled"
    for bad in (dict(name=""), dict(category="magic"), dict(start_date=""), dict(start_date="2026-13-40"),
                dict(expected_end=D(30)), dict(completed_on=D(-3))):
        add_treatment(c, wid, **bad)
        assert flashes(c)
    with app.app_context():
        assert Treatment.query.count() == 1  # nothing invalid was saved


# --------------------------------------------------------------------------- medications
def test_medication_status_comes_only_from_saved_dates(app):
    c, wid = signup(app, "m@x.org")
    c.post("/my/care/medications", data=dict(name="NoDates"))
    c.post("/my/care/medications", data=dict(name="Current", start_date=D(5), end_date=D(-5), route="Oral", wound_id=wid))
    c.post("/my/care/medications", data=dict(name="Open", start_date=D(5)))
    c.post("/my/care/medications", data=dict(name="Past", start_date=D(30), end_date=D(10)))
    c.post("/my/care/medications", data=dict(name="Bad", start_date=D(1), end_date=D(5)))  # end before start
    c.post("/my/care/medications", data=dict(name="BadRoute", route="Nasal spray"))
    with app.app_context():
        st = {m.name: m.status()[0] for m in Medication.query.all()}
    assert st == {"NoDates": "unknown", "Current": "active", "Open": "open", "Past": "ended"}
    html = page(c, tab="medications")
    assert "Dates not recorded" in html and "Previous medicines" in html and "Not linked to a wound" in html
    assert "Patient-entered" in html
    # overview: an undated medicine is not counted as active
    with app.app_context():
        from app.treatment import overview
        ov = overview(Patient.query.one())
        assert ov["n_meds"] == 4 and ov["n_meds_active"] == 2


def test_medication_edit_stop_archive_and_clinician_records_read_only(app):
    c, wid = signup(app, "me@x.org")
    c.post("/my/care/medications", data=dict(name="Cefalexin", start_date=D(5)))
    with app.app_context():
        mid = Medication.query.one().id
        p = Patient.query.one()
        doc = Medication(patient_id=p.id, name="Doctor med", source="prescribed", verified_by=p.doctor_id)
        db.session.add(doc)
        db.session.commit()
        did = doc.id
    c.post(f"/my/care/medications/{mid}", data=dict(name="Cefalexin", dosage="250 mg", start_date=D(5)))
    c.post(f"/my/care/medications/{mid}/stop", data=dict(end_date=D(0)))
    with app.app_context():
        m = db.session.get(Medication, mid)
        assert m.dosage == "250 mg" and m.end_date == TODAY and m.source == "patient"
    for url in (f"/my/care/medications/{did}", f"/my/care/medications/{did}/stop", f"/my/care/medications/{did}/archive"):
        c.post(url, data=dict(name="Changed", end_date=D(0)))
    with app.app_context():
        d = db.session.get(Medication, did)
        assert d.name == "Doctor med" and d.end_date is None and not d.archived
    c.post(f"/my/care/medications/{mid}/archive")
    with app.app_context():
        assert db.session.get(Medication, mid).archived


# --------------------------------------------------------------------------- dressings
def test_dressing_records_and_consistency_never_assume_missed(app):
    c, wid = signup(app, "d@x.org")
    assert c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(-1))).status_code == 302  # future refused
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(10), next_due=D(10)))         # next not after
    with app.app_context():
        assert ScaffoldTreatment.query.count() == 0
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(20), next_due=D(17), dressing_type="Foam", performed_by="Nurse"))
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(17), next_due=D(14)))   # meets the D(17) plan
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(12), next_due=D(8)))    # D(14) plan met 2 days late
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(9), next_due=D(5)))     # D(8) plan met early; D(5) plan has no record
    with app.app_context():
        w = db.session.get(Wound, wid)
        c1 = dressing_consistency(w.treatments, TODAY)
        states = [p["state"] for p in c1["plans"]]
        assert states == ["on-time", "late", "on-time", "no-record"]
        assert c1["plans"][1]["days_late"] == 2
        assert c1["interval_median"] == 3 and c1["counts"]["missed"] == 0
        last = max(w.treatments, key=lambda t: t.applied_on)
        lid = last.id
    html = page(c, tab="dressings")
    assert "Planned date passed · no record saved" in html and "not</b> treated as a missed dressing" in html
    c.post(f"/my/care/dressings/{lid}/missed")  # the patient confirms
    with app.app_context():
        w = db.session.get(Wound, wid)
        assert [p["state"] for p in dressing_consistency(w.treatments, TODAY)["plans"]][-1] == "missed"
    c.post(f"/my/care/dressings/{lid}/missed", data=dict(undo="1"))
    with app.app_context():
        assert db.session.get(ScaffoldTreatment, lid).next_status is None
    # a planned date still in the future can't be marked missed
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(0), next_due=D(-3)))
    with app.app_context():
        fid = ScaffoldTreatment.query.order_by(ScaffoldTreatment.id.desc()).first().id
    c.post(f"/my/care/dressings/{fid}/missed")
    with app.app_context():
        assert db.session.get(ScaffoldTreatment, fid).next_status is None


def test_dressing_edit_archive_and_healing_progress_unaffected(app):
    c, wid = signup(app, "de@x.org")
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(3), dressing_type="Gauze"))
    with app.app_context():
        did = ScaffoldTreatment.query.one().id
    c.post(f"/my/care/dressings/{did}", data=dict(wound_id=wid, applied_on=D(3), dressing_type="Hydrocolloid", event="change"))
    with app.app_context():
        assert db.session.get(ScaffoldTreatment, did).dressing_type == "Hydrocolloid"
    assert c.get(f"/my/timeline?wound={wid}").status_code == 200  # Healing Progress still renders
    c.post(f"/my/care/dressings/{did}/archive")
    with app.app_context():
        w = db.session.get(Wound, wid)
        assert w.treatments == [] and len(w.all_treatments) == 1  # archived = hidden, kept


# --------------------------------------------------------------------------- timeline
def test_timeline_order_filters_and_valid_measurements_only(app):
    c, wid = signup(app, "tl@x.org")
    s1 = sid_of(upload(c, wid, photo(6.0, ruler=True), f"{D(20)}T09:00", ppc=PPC, source="detected-ruler"))
    s2 = sid_of(upload(c, wid, photo(5.0), f"{D(10)}T09:00"))  # no scale
    add_treatment(c, wid, start_date=D(15), review_date=D(-3))
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(12)))
    c.post("/my/care/medications", data=dict(name="Zinc", start_date=D(14), wound_id=wid))
    with app.test_request_context():
        p = Patient.query.one()
        ev = timeline(p)
        stamps = [e["at"] for e in ev]
        assert stamps == sorted(stamps, reverse=True)
        kinds = {e["kind"] for e in ev}
        assert {"treatment", "dressing", "medication", "measurement", "photo", "review"} <= kinds
        meas = [e for e in ev if e["kind"] == "measurement"]
        assert len(meas) == 1 and "cm²" in meas[0]["title"] and meas[0]["source"] == "AI image analysis"
        ph = [e for e in ev if e["kind"] == "photo"][0]
        assert "cm²" not in ph["title"] + ph["desc"]
        assert all(e["kind"] == "dressing" for e in timeline(p, kinds=["dressing"]))
        assert all(e["at"].date() >= TODAY - timedelta(days=13) for e in timeline(p, start=TODAY - timedelta(days=13)))
    html = page(c, tab="timeline", kind="measurement")
    assert "tt-ev k-measurement" in html and "tt-ev k-dressing" not in html and "tt-ev k-photo" not in html


# --------------------------------------------------------------------------- multi-wound & isolation
def test_multi_wound_records_never_mix(app):
    c, w1 = signup(app, "mw@x.org", "Left heel")
    w2 = add_wound(c, "Right hand")
    add_treatment(c, w1, name="Heel cleaning")
    add_treatment(c, w2, name="Hand topical", category="topical")
    c.post("/my/care/dressings", data=dict(wound_id=w2, applied_on=D(2), dressing_type="HandFoam"))
    html = page(c, tab="treatments", wound=w1)
    assert "Heel cleaning" in html and "Hand topical" not in html
    html = page(c, tab="dressings", wound=w1)
    assert "HandFoam" not in html
    html = page(c, tab="treatments")
    assert "Heel cleaning" in html and "Hand topical" in html
    with app.test_request_context():
        p = Patient.query.one()
        assert all(e["wound_id"] in (w1, None) for e in timeline(p, db.session.get(Wound, w1)))
        assert chart_data(p, db.session.get(Wound, w1))["dressings"] == []


def test_other_patients_cannot_see_or_change_records(app):
    a, wa = signup(app, "a@x.org")
    add_treatment(a, wa, name="Alice private care")
    a.post("/my/care/medications", data=dict(name="AliceMed"))
    a.post("/my/care/dressings", data=dict(wound_id=wa, applied_on=D(2), next_due=D(1)))
    a.post("/my/care/reminders", data=dict(title="Alice reminder", due_on=D(-2)))
    with app.app_context():
        tid, mid = Treatment.query.one().id, Medication.query.one().id
        did, rid = ScaffoldTreatment.query.one().id, CareReminder.query.one().id
    b, wb = signup(app, "b@x.org")
    for url in (f"/my/care/treatments/{tid}", f"/my/care/treatments/{tid}/complete", f"/my/care/treatments/{tid}/archive",
                f"/my/care/medications/{mid}", f"/my/care/medications/{mid}/stop", f"/my/care/medications/{mid}/archive",
                f"/my/care/dressings/{did}", f"/my/care/dressings/{did}/missed", f"/my/care/dressings/{did}/archive",
                f"/my/care/reminders/{rid}/done", f"/my/care/reminders/{rid}/delete"):
        assert b.post(url, data=dict(name="x", category="other", wound_id=wb, start_date=D(1), applied_on=D(1))).status_code == 404, url
    # creating records on someone else's wound
    assert add_treatment(b, wa).status_code == 404
    assert b.post("/my/care/dressings", data=dict(wound_id=wa, applied_on=D(1))).status_code == 404
    assert b.post("/my/care/medications", data=dict(name="x", wound_id=wa)).status_code == 404
    assert b.post("/my/care/reminders", data=dict(source_kind="treatment", source_id=tid)).status_code == 404
    assert b.get(f"/my/care/api/period?wound={wa}&start={D(30)}&end={D(0)}").status_code == 404
    assert b.get(f"/my/treatments?wound={wa}").status_code == 404
    for tab in ("overview", "treatments", "medications", "dressings", "timeline", "summary"):
        assert "Alice" not in page(b, tab=tab)
    assert "Alice" not in b.get("/my/reminders").get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Treatment, tid).name == "Alice private care" and not db.session.get(Treatment, tid).archived
        assert CareReminder.query.count() == 1
    # signed-out users are sent to sign in
    anon = app.test_client()
    assert anon.post("/my/care/treatments", data={}).status_code in (302, 401)
    assert anon.get("/my/care/api/period").status_code in (302, 401)


# --------------------------------------------------------------------------- correlation
def test_correlation_uses_valid_measurements_and_never_claims_causation(app):
    c, wid = signup(app, "co@x.org")
    upload(c, wid, photo(6.0, ruler=True), f"{D(30)}T09:00", ppc=PPC, source="detected-ruler")
    upload(c, wid, photo(5.0), f"{D(20)}T09:00")
    upload(c, wid, photo(3.5, ruler=True), f"{D(5)}T09:00", ppc=PPC, source="manual-ruler")
    add_treatment(c, wid, start_date=D(25))
    with app.test_request_context():
        p = Patient.query.one()
        w = db.session.get(Wound, wid)
        ch = chart_data(p, w)
        assert len(ch["photos"]) == 3 and len(ch["measurements"]) == 2
        assert all(m["measured"] for m in ch["measurements"])
        per = period(w, TODAY - timedelta(days=31), TODAY, "all")
        assert per["valid"] == 2 and per["unmeasured"] == 1 and per["change"]["cm2"] < 0
        text = " ".join(o[1] for o in per["observations"])
        assert "decreased" in text and "not counted as measurements" in text
        for banned in ("because", "caused", "due to", "effective", "worked", "improved by"):
            assert banned not in text.lower()
        one = period(w, TODAY - timedelta(days=21), TODAY - timedelta(days=19), "gap")
        assert one["change"] is None and one["first"] is None
        assert "No valid measurement" in " ".join(o[1] for o in one["observations"])
    html = page(c, tab="correlation", wound=wid)
    assert "AI-assisted observations, not clinical conclusions" in html and "corrData" in html
    r = c.get("/my/care/api/period", query_string=dict(wound=wid, start=D(31), end=D(0)))
    assert r.status_code == 200 and r.json["valid"] == 2 and "not a clinical conclusion" in r.json["caveat"]
    assert c.get("/my/care/api/period", query_string=dict(wound=wid, start=D(1), end=D(5))).status_code == 400


def test_smart_summary_labels_sources_and_lists_missing(app):
    c, wid = signup(app, "su@x.org")
    upload(c, wid, photo(5.0), f"{D(10)}T09:00")
    add_treatment(c, wid)  # no review date
    c.post("/my/care/medications", data=dict(name="Undated"))
    with app.test_request_context():
        p = Patient.query.one()
        s = smart_summary(p)["sections"]
    assert s["treatments"] and s["treatments"][0][2] == "patient"
    assert any("No review date" in m for m in s["missing"]) and any("No start date" in m for m in s["missing"])
    assert any("no valid (scale-confirmed) measurement" in m for m in s["missing"])
    assert "cm²" not in " ".join(x[1] for x in s["measurements"])
    html = page(c, tab="summary", wound=wid)
    assert "Patient-entered" in html and "AI image analysis" in html and "Clinician-verified" in html and "Missing information" in html


# --------------------------------------------------------------------------- reminders
def test_care_reminders_from_records_dedupe_done_delete(app):
    c, wid = signup(app, "r@x.org")
    add_treatment(c, wid, review_date=D(-5))
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(1), next_due=D(-2)))
    with app.app_context():
        tid, did = Treatment.query.one().id, ScaffoldTreatment.query.one().id
    html = c.get("/my/reminders").get_data(as_text=True)
    assert "Dates from your records" in html and "Review: Saline cleaning" in html
    c.post("/my/care/reminders", data=dict(source_kind="treatment", source_id=tid))
    c.post("/my/care/reminders", data=dict(source_kind="treatment", source_id=tid))  # duplicate ignored
    c.post("/my/care/reminders", data=dict(source_kind="dressing", source_id=did))
    c.post("/my/care/reminders", data=dict(title="Clinic visit", due_on=D(1), kind="appointment", due_time="10:30"))
    c.post("/my/care/reminders", data=dict(title="", due_on=D(1)))  # invalid
    with app.app_context():
        rows = CareReminder.query.order_by(CareReminder.due_on).all()
        assert [(r.kind, r.due_on) for r in rows] == [("appointment", TODAY - timedelta(days=1)),
                                                      ("dressing", TODAY + timedelta(days=2)),
                                                      ("review", TODAY + timedelta(days=5))]
        assert rows[0].state()[0] == "overdue" and rows[0].due_time == "10:30"
        rid = rows[1].id
    html = c.get("/my/reminders").get_data(as_text=True)
    assert "Date passed" in html and "Upcoming" in html and "Clinic visit" in html
    c.post(f"/my/care/reminders/{rid}/done")
    with app.app_context():
        assert db.session.get(CareReminder, rid).done_at is not None
    assert "Done" in c.get("/my/reminders").get_data(as_text=True)
    c.post(f"/my/care/reminders/{rid}/delete")
    with app.app_context():
        assert db.session.get(CareReminder, rid) is None and CareReminder.query.count() == 2


# --------------------------------------------------------------------------- persistence, deletion, reports
def test_records_persist_across_app_restarts_and_wound_delete_cleans_up(app):
    c, wid = signup(app, "p@x.org")
    w2 = add_wound(c, "Elbow")
    add_treatment(c, wid)
    c.post("/my/care/medications", data=dict(name="Linked", wound_id=wid))
    c.post("/my/care/reminders", data=dict(source_kind="treatment", source_id=1, due_on=D(-1)))
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    app2 = create_app(SQLALCHEMY_DATABASE_URI=uri, UPLOAD_FOLDER=app.config["UPLOAD_FOLDER"], CSRF_DISABLED=True,
                      OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)
    with app2.app_context():
        assert Treatment.query.count() == 1 and Medication.query.count() == 1 and CareReminder.query.count() == 1
    assert c.post(f"/my/wounds/{wid}/delete").status_code == 302
    with app.app_context():
        assert Treatment.query.count() == 0 and CareReminder.query.count() == 0
        assert CareActivity.query.filter_by(wound_id=wid).count() == 0
        m = Medication.query.one()
        assert m.wound_id is None  # the medicine is kept; only its wound link is cleared
        assert db.session.get(Wound, w2) is not None


def test_report_includes_tracker_records_for_this_wound_only(app):
    c, wid = signup(app, "rep@x.org")
    w2 = add_wound(c, "Other wound")
    upload(c, wid, photo(6.0, ruler=True), f"{D(30)}T09:00", ppc=PPC, source="detected-ruler")
    add_treatment(c, wid, name="Heel cleaning", clinician="Dr Rao")
    add_treatment(c, w2, name="OtherWoundCare")
    c.post("/my/care/medications", data=dict(name="HeelMed", route="Topical", start_date=D(10), end_date=D(-10), wound_id=wid))
    c.post("/my/care/medications", data=dict(name="OtherMed", wound_id=w2))
    c.post("/my/care/medications", data=dict(name="ArchivedMed"))
    c.post("/my/care/dressings", data=dict(wound_id=wid, applied_on=D(3), dressing_type="Foam", performed_by="Nurse", next_due=D(1)))
    with app.app_context():
        aid = Medication.query.filter_by(name="ArchivedMed").one().id
    c.post(f"/my/care/medications/{aid}/archive")
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        from app.models import MedicalReport
        import json
        rep = MedicalReport.query.one()
        snap = rep.data
    names = [m["name"] for m in snap["medications"]["patient_reported"]]
    assert names == ["HeelMed"] and snap["medications"]["patient_reported"][0]["route"] == "Topical"
    assert [t["name"] for t in snap["treatment_records"]] == ["Heel cleaning"]
    assert snap["treatments"][0]["dressing_type"] == "Foam" and snap["treatments"][0]["performed_by"] == "Nurse"
    assert snap["care_timeline"] and snap["correlation"] and "OtherWoundCare" not in json.dumps(snap)
    pdf = c.get(r.headers["Location"].rstrip("/") + "/pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
