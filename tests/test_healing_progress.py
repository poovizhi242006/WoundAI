"""Healing Progress end to end: reference (ruler / sticker) detection that only suggests a scale, photos with
and without a confirmed scale, older photos uploaded later, wrong capture dates, comparison of any two
check-ins, progress messages, the timeline and the graph. Photos are synthetic scenes (tests/scenes.py).
"""
import json
import re
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest

from app import db
from app.analysis.reference import detect_reference
from app.models import Scan, ScanAnalysis
from app.tracking import compare_scans
from tests.scenes import add_ruler, add_sticker, scene
from tests.test_tracking import app, chart, jpg, signup  # noqa: F401  (fixture + helpers)

PPC = 60.0


def photo(area, ruler=False, seed=3):
    img, _, _ = scene(tone="medium", area=area, landmarks=True, seed=seed, px_per_cm=PPC)
    return add_ruler(img, PPC) if ruler else img


def upload(c, wid, img, when, ppc=None, source=None):
    """Upload one photo; ``ppc`` set = the user confirmed a scale (``source`` says how)."""
    marks = [dict(roi=None, ppc=ppc, calibrated=bool(ppc), scale_source=source)]
    r = c.post(f"/my/upload?wound={wid}", content_type="multipart/form-data", data=dict(
        image=[(jpg(img), "w.jpg")], px_per_cm="40", taken_at=when, photo_marks=json.dumps(marks)))
    return r


def sid_of(r):
    assert r.status_code == 302, r.status_code
    return int(r.headers["Location"].rstrip("/").rsplit("/", 1)[-1])


# --------------------------------------------------------------------------- reference detection
@pytest.mark.parametrize("ppc,angle", [(35, 0), (60, 12), (60, -25), (100, 0)])
def test_ruler_suggestion_matches_true_scale(ppc, angle):
    base, _, _ = scene(px_per_cm=ppc, seed=3)
    r = detect_reference(add_ruler(base, ppc, angle=angle, length_cm=6 if ppc == 100 else 8))
    assert r and r["kind"] == "ruler"
    assert abs(r["px_per_cm"] - ppc) / ppc < 0.03


@pytest.mark.parametrize("shape,colour", [("circle", (245, 245, 245)), ("square", (200, 120, 30))])
def test_sticker_suggestion_matches_true_scale(shape, colour):
    base, _, _ = scene(px_per_cm=60, seed=3)
    r = detect_reference(add_sticker(base, 60, diameter_cm=2.0, colour=colour, shape=shape), sticker_cm=2.0)
    assert r and r["kind"] == "sticker" and abs(r["px_per_cm"] - 60) / 60 < 0.04


@pytest.mark.parametrize("seed,objects", [(1, ()), (2, ("dark-box",)), (4, ("red-cloth", "brown-floor")), (6, ("clothing",))])
def test_no_reference_means_no_suggestion(seed, objects):
    img, _, _ = scene(seed=seed, objects=objects, landmarks=True, shadow=True)
    assert detect_reference(img) is None


def test_reference_endpoint_suggests_and_stores_nothing(app):
    c, wid = signup(app, "ref@x.org")
    r = c.post("/photo-reference", content_type="multipart/form-data",
               data=dict(image=[(jpg(photo(4.0, ruler=True)), "r.jpg")]))
    d = r.get_json()
    assert r.status_code == 200 and d["found"] and d["kind"] == "ruler" and abs(d["px_per_cm"] - PPC) / PPC < 0.03
    with app.app_context():
        assert Scan.query.count() == 0  # a suggestion is never a saved measurement
    d = c.post("/photo-reference", content_type="multipart/form-data",
               data=dict(image=[(jpg(photo(4.0)), "n.jpg")])).get_json()
    assert d["found"] is False and "mark a ruler by hand" in d["message"]


# --------------------------------------------------------------------------- the whole workflow
def test_mixed_photos_timeline_graph_and_messages(app):
    c, wid = signup(app, "mix@x.org")
    s1 = sid_of(upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="detected-ruler"))
    s2 = sid_of(upload(c, wid, photo(5.0), "2026-11-08T09:00"))                       # no ruler
    s4 = sid_of(upload(c, wid, photo(3.5, ruler=True), "2026-11-22T09:00", ppc=PPC, source="manual-ruler"))
    s3 = sid_of(upload(c, wid, photo(4.2), "2026-11-15T09:00"))                       # older photo uploaded last
    with app.app_context():
        rows = {s.id: s for s in Scan.query.all()}
        assert rows[s1].scale_source == "detected-ruler" and rows[s4].scale_source == "manual-ruler"
        assert rows[s2].scale_source is None and not rows[s2].calibrated
        est = {s: f"{rows[s].area_cm2:.2f} cm²" for s in (s2, s3)}  # stored estimates, never to be shown
        order = [s.id for s in rows[s1].wound.scans]
        assert order == [s1, s2, s3, s4]  # capture-date order, not upload order

        # measured vs unavailable messages
        m = compare_scans(rows[s1], rows[s4])
        assert m["size"] and m["messages"][0]["kind"] == "measured" and "decreased" in m["messages"][0]["text"]
        u = compare_scans(rows[s2], rows[s3])
        assert u["size"] is None and any("Physical measurement unavailable" in x["text"] for x in u["messages"])
        assert not any("%" in x["text"] and x["kind"] == "measured" for x in u["messages"])
        mixed = compare_scans(rows[s3], rows[s4])
        assert mixed["size"] is None and "earlier photo has no" in mixed["size_note"]

    data, page = chart(c, wid)
    assert [p["id"] for p in data["points"]] == [s1, s4]                    # valid measurements only
    assert {g["id"] for g in data["gaps"]} == {s2, s3}                      # shown as gaps, not values
    assert all(g["reason"] == "No confirmed ruler or sticker scale" for g in data["gaps"])
    assert all(p["area"] > 0 for p in data["points"])
    for s, txt in est.items():
        assert txt not in page, f"estimated area of scan {s} leaked onto the page"
    for n in range(1, 5):
        assert f"<b>{n}</b>" in page
    assert "Healing timeline" in page and "Uploaded" in page and "Latest progress" in page
    assert "No confirmed ruler or sticker scale" not in page and "Physical measurement" not in page   # patient page: no physical UI

    # any two check-ins; default = previous vs latest
    page = c.get(f"/my/timeline?wound={wid}&a={s1}&b={s4}").get_data(as_text=True)
    cmp = page.split('id="compare"')[1].split("</section>")[0]
    assert "Compare check-ins" in page and "Measured wound area has decreased" not in cmp and "cm²" not in cmp
    page = c.get(f"/my/timeline?wound={wid}&a={s2}&b={s3}").get_data(as_text=True)
    assert "Physical measurement unavailable" not in page
    assert "Measured wound area has" not in page.split('id="compare"')[1].split("</section>")[0]


def test_compare_ignores_other_patients_scans(app):
    c, wid = signup(app, "own@x.org")
    a = sid_of(upload(c, wid, photo(5.0), "2026-11-01T09:00"))
    b = sid_of(upload(c, wid, photo(4.0), "2026-11-08T09:00"))
    c2, wid2 = signup(app, "other@x.org")
    other = sid_of(upload(c2, wid2, photo(3.0, seed=5), "2026-11-03T09:00"))
    page = c.get(f"/my/timeline?wound={wid}&a={other}&b={b}").get_data(as_text=True)
    assert f"/scans/{other}/" not in page and f"scan_id={other}" not in page
    assert f"/scans/{a}/" in page or f"/my/scans/{a}" in page  # fell back to the patient's own pair
    assert c.post(f"/scans/{other}/scale", data=dict(x1=0, y1=0, x2=60, y2=0, cm=1, confirmed=1)).status_code == 404
    assert c.post(f"/scans/{other}/reference").status_code == 404


# --------------------------------------------------------------------------- dates
def test_future_and_invalid_capture_dates_are_refused(app):
    c, wid = signup(app, "date@x.org")
    future = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    r = upload(c, wid, photo(4.0), future)
    assert r.status_code == 302 and "/my/upload" in r.headers["Location"]
    r = upload(c, wid, photo(4.0), "12/12/2026")
    assert "/my/upload" in r.headers["Location"]
    with app.app_context():
        assert Scan.query.count() == 0  # nothing saved with an invented or impossible date


def test_unconfirmed_date_is_flagged_and_correction_keeps_analysis(app):
    c, wid = signup(app, "fix@x.org")
    s1 = sid_of(upload(c, wid, photo(5.0), "2026-11-01T09:00"))
    s2 = sid_of(upload(c, wid, photo(4.0), "2026-11-10T09:00"))
    with app.app_context():  # an old record whose capture date is after its upload time (as scans 14/16/17 were)
        s = db.session.get(Scan, s1)
        s.created_at = datetime(2026, 11, 5, 9, 0)
        s.taken_at = datetime(2026, 11, 20, 9, 0)
        db.session.commit()
        before = {k: getattr(s, k) for k in ("method", "confidence", "area_cm2", "mask_path", "created_at")}
        hist = ScanAnalysis.query.filter_by(scan_id=s1).count()
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert "Date unconfirmed" in page and "can't be right" in page
    with app.app_context():
        assert [x.id for x in db.session.get(Scan, s1).wound.scans] == [s2, s1]  # unchanged until corrected
    c.post(f"/my/scans/{s1}/date", data=dict(taken_at="2026-11-01T09:00"))
    with app.app_context():
        s = db.session.get(Scan, s1)
        assert s.taken_at == datetime(2026, 11, 1, 9, 0) and s.date_issue is None
        assert {k: getattr(s, k) for k in before} == before                       # analysis + upload time kept
        assert ScanAnalysis.query.filter_by(scan_id=s1).count() == hist
        assert [x.id for x in s.wound.scans] == [s1, s2]
    assert "Date unconfirmed" not in c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)


# --------------------------------------------------------------------------- confirming a scale later
def test_confirmed_scale_on_stored_photo_measures_existing_outline(app):
    c, wid = signup(app, "scale@x.org")
    sid = sid_of(upload(c, wid, photo(4.0, ruler=True), "2026-11-01T09:00"))  # ruler visible, not confirmed
    with app.app_context():
        s = db.session.get(Scan, sid)
        assert not s.calibrated and not s.measured and s.outlined
        mask_before, px = s.mask_path, int(np.count_nonzero(cv2.imread(f"{app.config['UPLOAD_FOLDER']}/{s.mask_path}", 0)))
    d = c.post(f"/scans/{sid}/reference").get_json()
    assert d["found"] and d["kind"] == "ruler"
    line = dict(x1=d["p1"][0], y1=d["p1"][1], x2=d["p2"][0], y2=d["p2"][1], cm=d["cm"], source="detected-ruler")
    c.post(f"/scans/{sid}/scale", data=line)  # not confirmed: nothing applied
    with app.app_context():
        assert not db.session.get(Scan, sid).calibrated
    c.post(f"/scans/{sid}/scale", data=dict(line, confirmed="1"))
    with app.app_context():
        s = db.session.get(Scan, sid)
        assert s.calibrated and s.measured and s.scale_source == "detected-ruler" and s.mask_path == mask_before
        assert abs(s.px_per_cm - PPC) / PPC < 0.03
        assert abs(s.area_cm2 - px / s.px_per_cm ** 2) < 0.01
        h = ScanAnalysis.query.filter_by(scan_id=sid).all()
        assert len(h) == 1 and not h[0].calibrated  # the outline-only result is kept in the history
    data, page = chart(c, wid)
    assert [p["id"] for p in data["points"]] == [sid]
    c.post(f"/scans/{sid}/scale", data=dict(action="clear"))
    with app.app_context():
        s = db.session.get(Scan, sid)
        assert not s.calibrated and not s.measured and s.outlined and s.scale_source is None


def test_implausible_scale_is_refused(app):
    c, wid = signup(app, "bad@x.org")
    sid = sid_of(upload(c, wid, photo(4.0), "2026-11-01T09:00"))
    c.post(f"/scans/{sid}/scale", data=dict(x1=0, y1=0, x2=1, y2=0, cm=10, confirmed="1"))  # 0.1 px/cm
    with app.app_context():
        assert not db.session.get(Scan, sid).calibrated


def test_manual_box_correction_stays_consistent_with_timeline(app):
    c, wid = signup(app, "box@x.org")
    s1 = sid_of(upload(c, wid, photo(6.0, ruler=True), "2026-11-01T09:00", ppc=PPC, source="manual-ruler"))
    s2 = sid_of(upload(c, wid, photo(5.0, ruler=True), "2026-11-08T09:00", ppc=PPC, source="manual-ruler"))
    with app.app_context():
        before = db.session.get(Scan, s2).area_cm2
    r = c.post(f"/scans/{s2}/correct", data=dict(mode="box", roi_x=380, roi_y=230, roi_w=440, roi_h=420))
    assert r.status_code == 302
    with app.app_context():
        s = db.session.get(Scan, s2)
        assert ScanAnalysis.query.filter_by(scan_id=s2).count() == 1 and s.calibrated
        after = s.area_cm2
    data, page = chart(c, wid)
    assert [p["id"] for p in data["points"]] == [s1, s2]
    assert data["points"][1]["area"] == round(after, 3)
    assert "Manually corrected" in page
    assert before > 0 and after > 0


def test_dashboard_shows_no_estimated_area_without_confirmed_scale(app):
    """The home dashboard follows the Healing Progress rule: cm² only for a confirmed scale."""
    c, wid = signup(app, "home@x.org")
    s1 = sid_of(upload(c, wid, photo(6.0), "2026-11-01T09:00"))                       # no ruler
    s2 = sid_of(upload(c, wid, photo(5.0), "2026-11-08T09:00"))                       # no ruler
    with app.app_context():
        est = {s: f"{db.session.get(Scan, s).area_cm2:.2f}" for s in (s1, s2)}
        assert all(float(v) > 0 for v in est.values())  # outlines exist, estimates are stored
    page = c.get(f"/my/?wound={wid}").get_data(as_text=True)
    assert "Physical measurement unavailable" in page and "outline found" in page
    assert "Estimated scale" not in page and "estimated scale" not in page and "· estimated" not in page
    for s, v in est.items():
        assert v not in page, f"estimated area of scan {s} leaked onto the dashboard"

    s3 = sid_of(upload(c, wid, photo(4.0, ruler=True), "2026-11-15T09:00", ppc=PPC, source="manual-ruler"))
    with app.app_context():
        real = f"{db.session.get(Scan, s3).area_cm2:.2f}"
    page = c.get(f"/my/?wound={wid}").get_data(as_text=True)
    assert f"{real}<small> cm²</small>" in page and "Confirmed scale" in page
    assert est[s1] not in page  # week-1 photo still has no confirmed scale
