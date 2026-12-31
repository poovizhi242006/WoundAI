"""End-to-end: dated photo check-ins with notes and symptoms -> Healing Progress -> versioned PDF reports.

Covers photo-date editing, symptom storage, the valid-points-only graph, report contents, PDF output,
version history, medication rules, clinician review and cross-patient isolation.
"""
import base64
import json
import os
import re
import tempfile
import zlib
from datetime import datetime, timedelta
from io import BytesIO

import cv2
import pytest

from app import create_app, db
from app.models import CheckinDetail, MedicalReport, Medication, Scan, Wound
from scripts.synthetic import synthetic_wound


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    # Core PDF fonts keep the text extractable for these assertions (the app embeds DejaVu Sans by default).
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)


def signup(app, email, name="Pat"):
    c = app.test_client()
    c.post("/register", data=dict(name=name, email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Left heel", etiology="Diabetic foot ulcer"))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def jpg(size, seed):
    img, _ = synthetic_wound(size, 60, seed=seed)
    return BytesIO(cv2.imencode(".jpg", img)[1].tobytes())


def upload(c, wid, size, seed, day, notes="", calibrated=True, **sym):
    marks = [dict(roi=None, ppc=60, calibrated=calibrated)]
    data = dict(image=[(jpg(size, seed), "a.jpg")], px_per_cm="60", calibrated="1" if calibrated else "",
                taken_at=f"2026-11-{day:02d}T09:00", notes=notes, photo_marks=json.dumps(marks), **sym)
    r = c.post(f"/my/upload?wound={wid}", data=data, content_type="multipart/form-data")
    assert r.status_code == 302, r.status_code


def scans(app, wid):
    with app.app_context():
        return [(s.id, s.taken_at, s.notes, s.area_cm2) for s in db.session.get(Wound, wid).scans]


def five_checkins(app, c, wid):
    sizes, days = [2.8, 2.5, 2.2, 1.9, 1.6], [1, 8, 15, 22, 26]
    for i, (size, day) in enumerate(zip(sizes, days)):
        upload(c, wid, size, 100 + i, day=day, notes=f"Week {i + 1} note",
               pain_score=str(6 - i), sym_redness="yes" if i < 2 else "no", sym_fever="no")
    return scans(app, wid)


def chart(app, wid):
    """The measurement-graph data the backend still builds (kept for clinical use and reports; the patient
    Healing Progress page no longer draws a physical-measurement graph). None when there are no valid points."""
    from app.models import Wound as _W
    from app.portal import _chart_data, _measured_progress
    with app.test_request_context():
        w = db.session.get(_W, wid)
        d = json.loads(app.json.dumps(_chart_data(w, _measured_progress(w)["valid"])))
    return d if d["points"] else None


def pdf_text(data):
    """Rough text extraction from reportlab's Flate streams (no extra packages)."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1).strip()
        try:
            if raw.endswith(b"~>"):  # reportlab wraps streams in ASCII85
                raw = base64.a85decode(raw[:-2].replace(b"\n", b"").replace(b"\r", b""))
            out.append(zlib.decompress(raw).decode("latin-1"))
        except (zlib.error, ValueError):
            pass
    return "\n".join(out)


# ------------------------------------------------------------------ Phase 2: photos, dates, details


def test_five_dated_checkins_stay_under_one_wound_in_date_order(app):
    c, wid = signup(app, "a@x.io")
    rows = five_checkins(app, c, wid)
    assert len(rows) == 5
    assert [r[1] for r in rows] == sorted(r[1] for r in rows)
    assert [r[2] for r in rows] == [f"Week {i} note" for i in range(1, 6)]
    with app.app_context():
        assert Wound.query.count() == 1
        d = db.session.get(Scan, rows[0][0]).detail
        assert d.pain_score == 6 and d.redness is True and d.fever is False
        assert d.swelling is None and d.discharge is None  # unanswered stays "not reported", never "no"
        assert d.quality and d.quality["overall"] in ("good", "warn", "poor")
    page = c.get(f"/my/scans/{rows[0][0]}").get_data(as_text=True)
    assert "Check-in details" in page and "Week 1 note" in page and "Pain" in page and "6/10" in page


def test_editing_photo_date_reorders_history_without_touching_measurements(app):
    c, wid = signup(app, "b@x.io")
    rows = five_checkins(app, c, wid)
    first_id, first_area = rows[0][0], rows[0][3]
    r = c.post(f"/my/scans/{first_id}/date", data=dict(taken_at="2026-11-27T10:30"))
    assert r.status_code == 302
    after = scans(app, wid)
    assert after[-1][0] == first_id and after[-1][3] == first_area  # moved to the end, same measurement
    assert after[-1][1] == datetime(2026, 11, 27, 10, 30)
    # future and malformed dates are refused
    future = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    c.post(f"/my/scans/{first_id}/date", data=dict(taken_at=future))
    c.post(f"/my/scans/{first_id}/date", data=dict(taken_at="not a date"))
    assert scans(app, wid)[-1][1] == datetime(2026, 11, 27, 10, 30)


def test_other_patient_cannot_change_photo_date(app):
    c, wid = signup(app, "c@x.io")
    upload(c, wid, 2.5, 1, day=3)
    sid = scans(app, wid)[0][0]
    other, _ = signup(app, "d@x.io", "Other")
    assert other.post(f"/my/scans/{sid}/date", data=dict(taken_at="2026-11-05T09:00")).status_code == 404
    assert scans(app, wid)[0][1] == datetime(2026, 11, 3, 9, 0)


# ------------------------------------------------------------------ Phase 4: healing progress


def test_healing_progress_plots_only_valid_dated_points(app):
    c, wid = signup(app, "e@x.io")
    upload(c, wid, 2.6, 1, day=2, notes="baseline")
    upload(c, wid, 2.2, 2, day=9, calibrated=False, notes="no ruler")  # estimated scale: not a valid point
    upload(c, wid, 1.8, 3, day=16)
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    pts = chart(app, wid)["points"]
    assert [p["t"] for p in pts] == ["2026-11-02T09:00", "2026-11-16T09:00"]
    assert all(p["area"] > 0 for p in pts)
    assert "is not plotted" not in page          # no physical graph on the patient page
    assert "Photo timeline" in page and "“baseline”" in page and "Outline only · no confirmed scale" in page
    assert "Activity timeline" in page and "Symptoms reported" not in page


# ------------------------------------------------------------------ Phase 5-7: reports


def test_report_generation_snapshot_pdf_and_history(app):
    c, wid = signup(app, "f@x.io")
    five_checkins(app, c, wid)
    c.post(f"/wounds/{wid}/treatments", data=dict(applied_on="2026-11-01", event="application", product="Scaffold A",
                                                  exudate="moderate", pain_score="5", lot_number="L-12"))
    c.post("/my/medical-history", data=dict(conditions="Type 2 diabetes", allergies="Penicillin"))
    c.post("/my/medications", data=dict(name="Metformin", dosage="500 mg", frequency="twice daily", source="prescribed"))
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        rep = MedicalReport.query.one()
        snap = rep.data
        assert re.fullmatch(r"WSR-\d{4}-\d{6}", rep.report_no) and rep.version == 1
        assert snap["counts"]["photos"] == 5 and len(snap["photos"]) == 5
        assert snap["photos"][0]["initial"] and snap["photos"][-1]["latest"]
        assert [p["notes"] for p in snap["photos"]] == [f"Week {i} note" for i in range(1, 6)]
        assert snap["photos"][0]["symptoms"]["pain"] == 6 and snap["photos"][0]["symptoms"]["swelling"] is None
        assert snap["history"]["allergies"] == "Penicillin"
        assert snap["treatments"][0]["product"] == "Scaffold A" and snap["treatments"][0]["pain"] == 5
        assert snap["medications"]["verified"] == []  # a patient cannot create a verified prescription
        assert snap["medications"]["patient_reported"][0]["name"] == "Metformin"
        assert "Verified medication information" in snap["missing"] and "Clinician review" in snap["missing"]
        assert all(m["area_cm2"] > 0 for m in snap["measurements"])
        assert snap["summary"]["source"].startswith("Rule-based")
        text = " ".join(snap["summary"]["paragraphs"]).lower()
        for banned in ("diagnos", "prescri", "guarantee", "is healing", "effective"):
            assert banned not in text.replace("does not by itself establish healing", "")
        path = os.path.join(app.config["UPLOAD_FOLDER"], rep.pdf_path)
    data = open(path, "rb").read()
    assert data.startswith(b"%PDF") and data.rstrip().endswith(b"%%EOF")
    assert len(re.findall(rb"/Type /Page\b", data)) >= 6
    txt = pdf_text(data)
    for needle in ("PATIENT WOUND", "MONITORING REPORT", "No verified medication information available.", "Disclaimer",
                   "Medicine & Treatment History", "A. Medication information", "Patient-reported", "Metformin", "Penicillin", "Healing progress graph", "Clinician review"):
        assert needle in txt, needle

    view = c.get(f"/my/reports/{rep.id}")
    assert view.status_code == 200 and rep.report_no in view.get_data(as_text=True)
    dl = c.get(f"/my/reports/{rep.id}/pdf?download=1")
    assert dl.status_code == 200 and dl.mimetype == "application/pdf"
    assert re.search(r'attachment; filename=WoundScanAI_PatientReport_W-\d{4}_\d{4}-\d{2}-\d{2}_v1\.pdf', dl.headers["Content-Disposition"])
    inline = c.get(f"/my/reports/{rep.id}/pdf")
    assert "attachment" not in inline.headers.get("Content-Disposition", "") and inline.data.startswith(b"%PDF")

    # regenerate: a new version, the old one untouched
    upload(c, wid, 1.4, 200, day=28, notes="later")
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        reps = MedicalReport.query.order_by(MedicalReport.version).all()
        assert [x.version for x in reps] == [1, 2] and reps[0].pdf_path != reps[1].pdf_path
        assert reps[0].data["counts"]["photos"] == 5 and reps[1].data["counts"]["photos"] == 6
    assert open(path, "rb").read() == data
    page = c.get("/my/reports").get_data(as_text=True)
    assert page.count("WSR-") >= 2 and "Generate new version" in page
    tl = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert "Medical report generated (version 2)" in tl


def test_reports_are_private_to_their_patient(app):
    c, wid = signup(app, "g@x.io")
    upload(c, wid, 2.4, 5, day=4)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    c.post("/my/medications", data=dict(name="Paracetamol"))
    with app.app_context():
        rid = MedicalReport.query.one().id
        mid = Medication.query.one().id
    other, other_wid = signup(app, "h@x.io", "Other")
    assert other.get(f"/my/reports/{rid}").status_code == 404
    assert other.get(f"/my/reports/{rid}/pdf").status_code == 404
    assert other.get(f"/my/reports/{rid}/pdf?download=1").status_code == 404
    assert other.post("/my/reports/generate", data=dict(wound_id=wid)).status_code == 404
    assert other.post(f"/my/medications/{mid}/delete").status_code == 404
    assert other.post(f"/my/reports/{rid}/review", data=dict(review_comments="x")).status_code == 403
    assert "WSR-" not in other.get("/my/reports").get_data(as_text=True)
    anon = app.test_client()
    assert anon.get(f"/my/reports/{rid}/pdf").status_code in (302, 401)
    # the PDF is not reachable through the photo-file route either
    assert anon.get(f"/uploads/reports/x.pdf").status_code == 404


def test_patient_cannot_review_or_prescribe(app):
    c, wid = signup(app, "i@x.io")
    upload(c, wid, 2.4, 5, day=4)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        rep = MedicalReport.query.one()
        rid, pid = rep.id, rep.patient_id
    assert c.post(f"/my/reports/{rid}/review", data=dict(reviewer_name="Me")).status_code == 403
    assert c.post(f"/my/patients/{pid}/prescriptions", data=dict(name="Drug")).status_code == 403
    with app.app_context():
        assert db.session.get(MedicalReport, rid).review_status == "unreviewed"
        assert Medication.query.count() == 0


def test_clinician_generates_reviews_and_prescribes_for_own_patient(app):
    from app.reports import create_report

    doc = app.test_client()
    doc.post("/register", data=dict(name="Dr Rao", email="dr@x.io", password="password1", role="doctor"))
    doc.post("/patients", data=dict(mrn="MRN-77", name="Clinic Patient", sex="female"))
    with app.app_context():
        from app.models import Patient, User

        p = Patient.query.filter_by(mrn="MRN-77").one()
        w = Wound(patient_id=p.id, label="Sacrum wound", location="Sacrum")
        db.session.add(w)
        db.session.commit()
        wid, pid = w.id, p.id
    r = doc.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        rid = MedicalReport.query.one().id
    assert doc.get(f"/my/reports/{rid}").status_code == 200
    doc.post(f"/my/patients/{pid}/prescriptions", data=dict(name="Amoxicillin", dosage="500 mg", frequency="3x daily",
                                                             prescriber="Dr Rao", report_id=rid))
    doc.post(f"/my/reports/{rid}/review", data=dict(reviewer_name="Dr Rao", review_comments="Seen; continue dressing."))
    with app.app_context():
        rep = db.session.get(MedicalReport, rid)
        assert rep.review_status == "reviewed" and rep.reviewer_name == "Dr Rao" and rep.reviewed_at
        assert rep.data["medications"]["verified"] == []  # the frozen snapshot is unchanged
        assert Medication.query.one().verified
        txt = pdf_text(open(os.path.join(app.config["UPLOAD_FOLDER"], rep.pdf_path), "rb").read())
        assert "Seen; continue dressing." in txt and "REVIEWED BY CLINICIAN" in txt
    doc.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        v2 = MedicalReport.query.filter_by(version=2).one()
        assert v2.data["medications"]["verified"][0]["name"] == "Amoxicillin" and v2.review_status == "unreviewed"
    # a patient account can't reach the clinician's report
    pat, _ = signup(app, "j@x.io")
    assert pat.get(f"/my/reports/{rid}").status_code == 404


def test_deleting_a_wound_removes_its_report_files(app):
    c, wid = signup(app, "k@x.io")
    upload(c, wid, 2.4, 5, day=4)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        path = os.path.join(app.config["UPLOAD_FOLDER"], MedicalReport.query.one().pdf_path)
    assert os.path.exists(path)
    c.post(f"/my/wounds/{wid}/delete")
    with app.app_context():
        assert MedicalReport.query.count() == 0 and CheckinDetail.query.count() == 0
    assert not os.path.exists(path)


def test_report_with_no_valid_measurements_says_so(app):
    c, wid = signup(app, "l@x.io")
    upload(c, wid, 2.4, 5, day=4, calibrated=False)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        snap = MedicalReport.query.one().data
        assert snap["counts"]["valid"] == 0 and snap["graph"] == [] and snap["comparison"] is None
        assert snap["measurements"] == []
        assert any("No photo has a valid" in p for p in snap["summary"]["paragraphs"])
        txt = pdf_text(open(os.path.join(app.config["UPLOAD_FOLDER"], MedicalReport.query.one().pdf_path), "rb").read())
    assert "Fewer than two valid measurements" in txt


# ------------------------------------------------------------------ Healing Progress panel


def test_progress_graph_data_is_real_ordered_and_updates_after_upload(app):
    c, wid = signup(app, "m@x.io")
    rows = five_checkins(app, c, wid)
    data = chart(app, wid)
    assert [p["id"] for p in data["points"]] == [r[0] for r in rows]          # one point per valid photo, by date
    assert [p["area"] for p in data["points"]] == [round(r[3], 3) for r in rows]
    assert data["points"][0]["prev"] is None and data["points"][1]["prev"] == round(rows[1][3] - rows[0][3], 3)
    assert data["points"][0]["thumb"] == f"/scans/{rows[0][0]}/file/crop" and data["points"][0]["notes"] == "Week 1 note"
    assert data["today"] and data["excluded"] == 0 and data["total"] == 5
    # editing a date re-orders the graph; the value stays with its photo
    c.post(f"/my/scans/{rows[0][0]}/date", data=dict(taken_at="2026-11-27T10:00"))
    data = chart(app, wid)
    assert data["points"][-1]["id"] == rows[0][0] and data["points"][-1]["area"] == round(rows[0][3], 3)
    # a new valid upload appears automatically; a refused one never becomes a point
    upload(c, wid, 1.3, 400, day=28)
    upload(c, wid, 1.2, 401, day=29, calibrated=False)
    data = chart(app, wid)
    assert len(data["points"]) == 6 and data["excluded"] == 1 and data["points"][-1]["t"].startswith("2026-11-28")


def test_progress_page_never_mixes_wounds(app):
    c, w1 = signup(app, "n@x.io")
    r = c.post("/my/profile", data=dict(action="wound", location="Right foot", etiology=""))
    w2 = int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))
    upload(c, w1, 2.6, 1, day=2, notes="left heel one")
    upload(c, w1, 2.2, 2, day=9)
    upload(c, w2, 4.0, 3, day=5, notes="right foot one")
    p1 = c.get(f"/my/timeline?wound={w1}").get_data(as_text=True)
    p2 = c.get(f"/my/timeline?wound={w2}").get_data(as_text=True)
    ids1 = {p["id"] for p in chart(app, w1)["points"]}
    ids2 = {p["id"] for p in chart(app, w2)["points"]}
    assert len(ids1) == 2 and len(ids2) == 1 and not ids1 & ids2
    assert "left heel one" in p1 and "right foot one" not in p1
    assert "right foot one" in p2 and "left heel one" not in p2
    assert f"W-{w1:04d}" in p1 and "Showing records for" in p1 and 'aria-current=page' in p1
    # another patient cannot use a wound id that is not theirs
    other, _ = signup(app, "o@x.io", "Other")
    page = other.get(f"/my/timeline?wound={w1}").get_data(as_text=True)
    assert "left heel one" not in page and "hpChartData" not in page
    assert other.post("/my/timeline/insights", data=dict(wound_id=w1)).status_code == 404


def test_progress_insights_use_records_and_flag_only_recorded_concerns(app):
    c, wid = signup(app, "p@x.io")
    upload(c, wid, 2.0, 1, day=2)
    upload(c, wid, 2.6, 2, day=9, pain_score="8", sym_fever="yes")          # larger area, fever, high pain
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert "Progress insights" in page and "Worth discussing with your care team" in page
    assert "Fever was reported on 09 Nov 2026." in page and "Pain of 8/10" in page
    assert "Recorded area increased by" in page
    body = page.split("data-ins-body>", 1)[1].split("</div>", 1)[0].lower()
    assert "recorded area increased" in body
    for banned in ("infection is", "diagnos", "is healing", "healed", "prescri", "treatment works"):
        assert banned not in body
    # without an AI key the AI button is hidden and the endpoint refuses
    assert "Write this with AI" not in page
    assert c.post("/my/timeline/insights", data=dict(wound_id=wid)).status_code == 400


def test_single_valid_measurement_shows_value_without_fake_trend(app):
    c, wid = signup(app, "q@x.io")
    upload(c, wid, 2.4, 1, day=3)
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert len(chart(app, wid)["points"]) == 1
    assert "One valid measurement so far" not in page and "Initial wound area" not in page and "Physical measurement" not in page
    c2, w2 = signup(app, "r@x.io")
    upload(c2, w2, 2.4, 1, day=3, calibrated=False)
    page = c2.get(f"/my/timeline?wound={w2}").get_data(as_text=True)
    assert chart(app, w2) is None and "One analysed photo so far" in page and "Physical measurement unavailable" not in page
