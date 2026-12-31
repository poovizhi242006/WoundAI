"""Healing Timeline scan management: view / exclude from tracking / restore / delete.

Excluding only flags a photo: the photo, its dates, measurement, AI analysis and history are untouched, and
it simply stops counting in the graph, area change, comparisons and report measurements. Restoring makes it
eligible again only if it already holds a valid measurement. Nothing is ever set to zero or invented.
"""
import json
import os
import re
import tempfile
from datetime import datetime

import pytest

from app import create_app, db
from app.models import MedicalReport, Scan, ScanAnalysis, ScanAssessment, ScanTrackingEvent, Wound
from app.reports import build_snapshot

FETCH = {"X-Requested-With": "fetch", "Accept": "application/json"}


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="")


def signup(app, email):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat", email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Left heel", etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def add_scan(app, wid, day, area, calibrated=True, method="deeplab", ai=None):
    """A stored check-in (the analysis already done), straight into the database."""
    with app.app_context():
        s = Scan(wound_id=wid, taken_at=datetime(2026, 11, day, 9, 0), image_path=f"p{wid}_{day}.jpg", px_per_cm=60,
                 calibrated=calibrated, method=method, area_cm2=area, length_cm=3.0 if area else None,
                 width_cm=2.0 if area else None, confidence=0.9,
                 ai_analysis=json.dumps(ai) if ai else None, ai_model="test-model" if ai else None,
                 created_at=datetime(2026, 11, day, 10, 0))
        db.session.add(s)
        db.session.commit()
        return s.id


def three(app, wid):
    return [add_scan(app, wid, 1, 10.0, ai={"summary": "Baseline review"}), add_scan(app, wid, 8, 8.0),
            add_scan(app, wid, 15, 6.0)]


def chart(app, wid):
    """The measurement-graph data the backend still builds (kept for clinical use and reports; the patient
    Healing Progress page no longer draws a physical-measurement graph). None when there are no valid points."""
    from app.models import Wound as _W
    from app.portal import _chart_data, _measured_progress
    with app.test_request_context():
        w = db.session.get(_W, wid)
        d = json.loads(app.json.dumps(_chart_data(w, _measured_progress(w)["valid"])))
    return d if d["points"] else None


def page(c, wid):
    r = c.get(f"/my/timeline?wound={wid}")
    assert r.status_code == 200
    return r.get_data(as_text=True)


def act(c, sid, action):
    return c.post(f"/my/scans/{sid}/tracking", data=dict(action=action), headers=FETCH)


def snapshot_of(app, sid):
    with app.app_context():
        s = db.session.get(Scan, sid)
        return {k: getattr(s, k) for k in ("taken_at", "created_at", "image_path", "area_cm2", "length_cm", "width_cm",
                                           "calibrated", "method", "confidence", "ai_analysis", "px_per_cm")}


# --------------------------------------------------------------------------- 1-6 exclude and restore
def test_exclude_removes_point_keeps_others_and_row_then_restore_brings_it_back(app):
    c, wid = signup(app, "a@x.io")
    a, b, d = three(app, wid)
    before = chart(app, wid)
    assert [p["id"] for p in before["points"]] == [a, b, d]

    r = act(c, b, "exclude")
    j = r.get_json()
    assert r.status_code == 200 and j["ok"] and j["changed"] and j["excluded"]
    assert [p["id"] for p in j["chart"]["points"]] == [a, d]                       # 2. point gone, 3. others stay
    assert j["summary"] == dict(valid=2, initial=10.0, latest=6.0, change_cm2=-4.0, change_pct=-40.0)

    html = page(c, wid)
    ch = chart(app, wid)
    assert [p["id"] for p in ch["points"]] == [a, d] and ch["hidden"] == 1
    assert any(g["id"] == b and "Excluded" in g["reason"] for g in ch["gaps"])      # shown as a gap, not a value
    assert f'id="scan-row-{b}"' in html and "Excluded from tracking" in html        # 4. still in the timeline
    row = re.search(rf'<tr id="scan-row-{b}" class="([^"]*)"', html).group(1)
    assert "sm-excluded" in row
    assert "Restore to healing tracking" in html and f'data-sm-view="{b}"' in html  # view stays available
    # Scan 3 is now compared with scan 1 (the excluded scan 2 is skipped), and the change is recalculated.
    assert "vs scan 1" in html and "-40.0%" in html

    r = act(c, b, "restore")                                                        # 5. restore
    j = r.get_json()
    assert j["ok"] and j["changed"] and not j["excluded"]
    assert [p["id"] for p in j["chart"]["points"]] == [a, b, d]                     # 6. point returns
    assert [p["id"] for p in chart(app, wid)["points"]] == [a, b, d]
    with app.app_context():
        assert [e.action for e in ScanTrackingEvent.query.filter_by(scan_id=b).order_by(ScanTrackingEvent.id)] == \
            ["excluded", "restored"]                                                # audit trail
        s = db.session.get(Scan, b)
        assert s.excluded_from_tracking is False and s.excluded_at is None


def test_exclusion_is_persisted_with_timestamp_and_user(app):
    c, wid = signup(app, "p@x.io")
    a, b, d = three(app, wid)
    act(c, a, "exclude")
    with app.app_context():
        s = db.session.get(Scan, a)
        w = db.session.get(Wound, wid)
        assert s.excluded_from_tracking and s.excluded_at and s.excluded_by == w.patient.doctor_id
        assert s.wound_id == wid and [x.id for x in w.scans] == [a, b, d]           # relations intact
        ev = ScanTrackingEvent.query.filter_by(scan_id=a).one()
        assert ev.action == "excluded" and ev.user_id == s.excluded_by


def test_repeated_action_is_a_no_op(app):
    c, wid = signup(app, "r@x.io")
    a, b, d = three(app, wid)
    assert act(c, b, "exclude").get_json()["changed"]
    j = act(c, b, "exclude").get_json()                                              # double click
    assert j["ok"] and not j["changed"] and "already excluded" in j["message"]
    assert act(c, b, "restore").get_json()["changed"]
    assert not act(c, b, "restore").get_json()["changed"]
    with app.app_context():
        assert ScanTrackingEvent.query.filter_by(scan_id=b).count() == 2


def test_bad_action_and_get_are_refused(app):
    c, wid = signup(app, "bad@x.io")
    a, b, d = three(app, wid)
    assert act(c, a, "delete").status_code == 400
    assert c.get(f"/my/scans/{a}/tracking").status_code == 405
    with app.app_context():
        assert not db.session.get(Scan, a).excluded_from_tracking


# --------------------------------------------------------------------------- 7 empty state
def test_excluding_every_scan_shows_empty_state_not_zero(app):
    c, wid = signup(app, "e@x.io")
    ids = three(app, wid)
    for sid in ids:
        assert act(c, sid, "exclude").get_json()["ok"]
    j = act(c, ids[0], "exclude").get_json()
    assert j["chart"]["points"] == [] and j["summary"]["valid"] == 0 and j["summary"]["initial"] is None
    html = page(c, wid)
    assert chart(app, wid) is None                                                       # no graph drawn
    assert "excluded from healing tracking by you" in html
    assert "No valid measurement yet" not in html and "Initial wound area" not in html   # no physical cards for patients
    assert not re.search(r"(?<![\d.])0\.00 cm²", html) and "Latest progress" not in html
    for sid in ids:
        assert f'id="scan-row-{sid}"' in html                                        # every photo still listed


# --------------------------------------------------------------------------- 8-9 no measurement
def test_exclude_and_restore_scan_without_measurement_creates_nothing(app):
    c, wid = signup(app, "n@x.io")
    a = add_scan(app, wid, 1, 10.0)
    u = add_scan(app, wid, 5, 4.0, calibrated=False)                                 # outline, no confirmed scale
    f = add_scan(app, wid, 9, None, method="review:low-confidence")                  # failed detection
    d = add_scan(app, wid, 12, 7.0)
    before = {sid: snapshot_of(app, sid) for sid in (u, f)}
    for sid in (u, f):
        assert act(c, sid, "exclude").get_json()["ok"]
        j = act(c, sid, "restore").get_json()
        assert j["ok"] and [p["id"] for p in j["chart"]["points"]] == [a, d]        # never becomes a point
    for sid in (u, f):
        assert snapshot_of(app, sid) == before[sid]                                  # no zero, no scale, no area
    with app.app_context():
        assert db.session.get(Scan, f).area_cm2 is None
        assert db.session.get(Scan, u).calibrated is False
        assert not db.session.get(Scan, u).measured
    html = page(c, wid)
    assert [p["id"] for p in chart(app, wid)["points"]] == [a, d]


# --------------------------------------------------------------------------- 10 nothing about the photo changes
def test_photo_history_and_ai_analysis_untouched(app):
    c, wid = signup(app, "h@x.io")
    a, b, d = three(app, wid)
    with app.app_context():
        db.session.add(ScanAnalysis(scan_id=a, method="deeplab", area_cm2=11.0, calibrated=True))
        db.session.commit()
    before = snapshot_of(app, a)
    act(c, a, "exclude")
    assert snapshot_of(app, a) == before
    with app.app_context():
        s = db.session.get(Scan, a)
        assert len(s.history) == 1 and s.history[0].area_cm2 == 11.0
        assert s.ai["summary"] == "Baseline review" and s.has_measurement and not s.measured
    html = page(c, wid)
    assert "Baseline review" in html                                                 # AI in the view dialog
    r = c.get(f"/my/scans/{a}")
    assert r.status_code == 200 and "Excluded from healing tracking" in r.get_data(as_text=True)
    act(c, a, "restore")
    assert snapshot_of(app, a) == before


def test_reports_list_excluded_photo_but_leave_it_out_of_measurements(app):
    c, wid = signup(app, "rep@x.io")
    a, b, d = three(app, wid)
    act(c, d, "exclude")
    with app.app_context():
        w = db.session.get(Wound, wid)
        snap = build_snapshot(w.patient, w)
        assert len(snap["photos"]) == 3
        ex = next(p for p in snap["photos"] if p["scan_id"] == d)
        assert ex["excluded"] and not ex["valid"] and ex["area_cm2"] == 6.0          # stored value kept, not used
        assert [m["scan_id"] for m in snap["measurements"]] == [a, b]
        assert snap["comparison"]["last"]["scan_id"] == b


# --------------------------------------------------------------------------- 11 authorisation
def test_other_patients_cannot_exclude_restore_or_delete(app):
    c, wid = signup(app, "own@x.io")
    a, b, d = three(app, wid)
    act(c, b, "exclude")
    other, _ = signup(app, "other@x.io")
    assert act(other, a, "exclude").status_code == 404
    assert act(other, b, "restore").status_code == 404
    assert other.post(f"/my/scans/{a}/delete", headers=FETCH).status_code == 404
    with app.app_context():
        assert not db.session.get(Scan, a).excluded_from_tracking
        assert db.session.get(Scan, b).excluded_from_tracking
        assert Scan.query.count() == 3
    assert f"scan-row-{a}" not in page(other, _)
    anon = app.test_client()
    assert anon.post(f"/my/scans/{a}/tracking", data=dict(action="exclude")).status_code in (302, 401)


# --------------------------------------------------------------------------- delete (separate, policy)
def test_delete_is_separate_and_removes_only_that_photo(app):
    c, wid = signup(app, "del@x.io")
    a, b, d = three(app, wid)
    r = c.post(f"/my/scans/{b}/delete", headers=FETCH)
    assert r.status_code == 200 and r.get_json()["ok"]
    with app.app_context():
        assert db.session.get(Scan, b) is None and Scan.query.count() == 2
    assert [p["id"] for p in chart(app, wid)["points"]] == [a, d]


def test_delete_blocked_by_clinician_record_offers_exclusion(app):
    c, wid = signup(app, "keep@x.io")
    a, b, d = three(app, wid)
    with app.app_context():
        db.session.add(ScanAssessment(scan_id=d, state="possible-closure", closure_status="confirmed"))
        w = db.session.get(Wound, wid)
        db.session.add(MedicalReport(report_no="R-1", patient_id=w.patient_id, wound_id=wid, review_status="reviewed",
                                     snapshot=json.dumps({"photos": [{"scan_id": a}]})))
        db.session.commit()
    for sid, why in ((d, "closure decision"), (a, "R-1")):
        r = c.post(f"/my/scans/{sid}/delete", headers=FETCH)
        j = r.get_json()
        assert r.status_code == 409 and j["restricted"] and why in j["error"] and "exclude" in j["hint"]
        r = c.post(f"/my/scans/{sid}/delete")                                         # plain form post too
        assert r.status_code == 302
    with app.app_context():
        assert Scan.query.count() == 3
    html = page(c, wid)
    assert html.count("data-blocked=") == 2
    assert act(c, a, "exclude").get_json()["ok"]                                       # exclusion still allowed


def test_unreviewed_report_does_not_block_delete(app):
    c, wid = signup(app, "unrev@x.io")
    a, b, d = three(app, wid)
    with app.app_context():
        w = db.session.get(Wound, wid)
        db.session.add(MedicalReport(report_no="R-2", patient_id=w.patient_id, wound_id=wid,
                                     snapshot=json.dumps({"photos": [{"scan_id": a}]})))
        db.session.commit()
    assert c.post(f"/my/scans/{a}/delete", headers=FETCH).get_json()["ok"]


# --------------------------------------------------------------------------- page wiring
def test_timeline_menu_and_exact_confirmation_texts(app):
    c, wid = signup(app, "ui@x.io")
    a, b, d = three(app, wid)
    html = page(c, wid)
    for sid in (a, b, d):
        assert f'data-sm-view="{sid}"' in html and f'/my/scans/{sid}/tracking' in html and f'/my/scans/{sid}/delete' in html
    assert html.count("Exclude from healing tracking</button>") == 3
    assert ("Are you sure you want to permanently delete this photo? This action may remove associated clinical "
            "records and cannot always be reversed.") in html
    js = c.get("/static/js/scan-manage.js").get_data(as_text=True)
    assert ("Exclude this photo from healing tracking? Your original photo and its history will remain available, "
            "but this scan will no longer contribute to healing progress calculations.") in js
    assert ("Restore this photo to healing tracking? If it contains a valid measurement, it will be included in "
            "eligible progress calculations again.") in js
    assert c.get("/static/css/scan-manage.css").status_code == 200


def test_latest_progress_and_default_comparison_skip_excluded(app):
    c, wid = signup(app, "lp@x.io")
    a, b, d = three(app, wid)
    act(c, d, "exclude")
    html = page(c, wid)
    assert "Scan 2 (" in html and "compared with scan 1" in html                      # latest eligible pair
    assert re.search(rf'name="b">.*?value="{b}" selected', html, re.S)                # default compare: 1 vs 2
