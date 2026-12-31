"""Longitudinal tracking of one wound: weekly photos, possible closure, failed detections, manual
correction with preserved history, clinician confirmation, and isolation between patients and wounds.

Photos are synthetic scenes with known ground truth (tests/scenes.py) and skin landmarks, so that
photos of the same limb can be aligned the way real photos (creases, hair, freckles) can.
"""
import json
import os
import re
import tempfile
from io import BytesIO

import cv2
import numpy as np
import pytest

from app import create_app, db
from app.analysis import analyze_image
from app.analysis.quality import assess
from app.analysis.segmentation import WoundSegmenter
from app.analysis.tracking import assess_photo, failure_reasons
from app.models import Scan, ScanAnalysis
from app.reports import build_snapshot, rule_based_summary
from tests.scenes import scene

PPC = 60.0
SIZES = [6.0, 5.0, 4.0, 3.0]  # initial, week 1, week 2, week 3 (cm²)


def weekly(area):
    return scene(tone="medium", area=area, landmarks=True)


def healed_photo():
    """The week-3 limb with the wound closed (skin inpainted), photographed again slightly rotated."""
    img, gt, _ = weekly(SIZES[-1])
    healed = cv2.inpaint(img, cv2.dilate(gt, np.ones((15, 15), np.uint8)), 7, cv2.INPAINT_TELEA)
    m = cv2.getRotationMatrix2D((600, 450), 4, 1.04)
    m[:, 2] += (20, -12)
    return cv2.warpAffine(healed, m, (1200, 900), borderMode=cv2.BORDER_REFLECT)


def jpg(img):
    return BytesIO(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)


def signup(app, email, location="Left wrist"):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat", email=email, password="password1"))
    return c, add_wound(c, location)


def add_wound(c, location):
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    return int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def upload(c, wid, img, day, calibrated=True):
    marks = [dict(roi=None, ppc=PPC, calibrated=calibrated)]
    r = c.post(f"/my/upload?wound={wid}", content_type="multipart/form-data", data=dict(
        image=[(jpg(img), "w.jpg")], px_per_cm=str(PPC), calibrated="1" if calibrated else "",
        taken_at=f"2026-11-{day:02d}T09:00", photo_marks=json.dumps(marks)))
    assert r.status_code == 302, r.status_code
    return int(r.headers["Location"].rstrip("/").rsplit("/", 1)[-1])


def _chart_from_backend(app, wid):
    """The measurement-graph data the backend still builds (kept for clinical use and reports; the patient
    Healing Progress page no longer draws a physical-measurement graph). None when there are no valid points."""
    from app.models import Wound as _W
    from app.portal import _chart_data, _measured_progress
    with app.test_request_context():
        w = db.session.get(_W, wid)
        d = json.loads(app.json.dumps(_chart_data(w, _measured_progress(w)["valid"])))
    return d if d["points"] else None


def chart(c, wid):
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    return _chart_from_backend(c.application, wid) or {"points": [], "closures": []}, page


def state(app, sid):
    with app.app_context():
        s = db.session.get(Scan, sid)
        a = s.assessment
        return dict(state=a.state, closure=a.closure_status, source=a.source, area=s.area_cm2, method=s.method,
                    reasons=[r["title"] for r in a.reasons], notes=a.notes, history=len(s.history))


# --------------------------------------------------------------------------- the weekly journey
def test_weekly_journey_to_possible_closure(app):
    c, wid = signup(app, "j@x.io")
    ids = [upload(c, wid, weekly(a)[0], day=1 + 7 * i) for i, a in enumerate(SIZES)]
    closure_id = upload(c, wid, healed_photo(), day=29)

    states = [state(app, i) for i in ids]
    assert states[0]["state"] == "detected"                                   # initial photo
    assert [s["state"] for s in states[1:]] == ["healing"] * 3                 # weeks 1-3: smaller each week
    for s, a in zip(states, SIZES):
        assert s["area"] == pytest.approx(a, rel=0.12)                        # calibrated, measured from the mask
    assert "not a clinical assessment" in states[1]["notes"][-1]

    cl = state(app, closure_id)
    assert cl["state"] == "possible-closure" and cl["closure"] == "ai-suggested"
    assert cl["area"] is None                                                 # no outline -> nothing measured (not 0)

    with app.app_context():                                                   # one wound, correct order
        scans = db.session.get(Scan, ids[0]).wound.scans
        assert [s.id for s in scans] == ids + [closure_id]

    # Graph: four valid points, no zero point, closure shown as a separate, AI-suggested event
    data, page = chart(c, wid)
    assert [p["id"] for p in data["points"]] == ids
    assert all(p["area"] > 0 for p in data["points"])
    assert data["closures"] == [dict(id=closure_id, t="2026-11-29T09:00", confirmed=False, href=f"/my/scans/{closure_id}")]
    assert "Possible Wound Closure Detected" in page and "requires clinical confirmation" in page
    assert "Possible closure · AI, unconfirmed" in page                       # status in the history table

    # Result page: closure wording, never a recovery claim, no clinician controls for a patient
    page = c.get(f"/my/scans/{closure_id}").get_data(as_text=True)
    assert "Possible Wound Closure Detected" in page
    assert "This may indicate wound closure, but it requires clinical confirmation." in page
    assert "AI-suggested" in page and "Not confirmed by a clinician" in page
    assert "Confirm closure" not in page and "0.00 cm²" not in page
    assert c.post(f"/scans/{closure_id}/closure", data=dict(decision="confirmed")).status_code == 403
    assert state(app, closure_id)["closure"] == "ai-suggested"

    # Activity timeline and report wording
    assert "Possible wound closure detected" in chart(c, wid)[1]
    with app.app_context():
        s = db.session.get(Scan, closure_id)
        text = " ".join(rule_based_summary(build_snapshot(s.wound.patient, s.wound)))
    assert "may indicate wound closure, but it requires clinical confirmation" in text
    assert "not recorded as 0 cm²" in text


def test_failed_detection_is_inconclusive_not_closure(app):
    c, wid = signup(app, "f@x.io")
    first = upload(c, wid, weekly(6.0)[0], day=1)
    blurred = upload(c, wid, cv2.GaussianBlur(healed_photo(), (0, 0), 9), day=8)
    s = state(app, blurred)
    assert s["state"] == "inconclusive" and s["closure"] is None and s["area"] is None
    assert any(r.startswith("Photo blurred") for r in s["reasons"])           # specific reason, from the quality check
    assert any("photo quality is not good enough" in n for n in s["notes"])
    data, _ = chart(c, wid)
    assert [p["id"] for p in data["points"]] == [first] and data["closures"] == []
    page = c.get(f"/my/scans/{blurred}").get_data(as_text=True)
    assert "Why no measurement was taken" in page and "Photo blurred" in page
    assert "not counted as 0 cm²" in page and "Possible Wound Closure" not in page


def test_wound_still_visible_is_never_closure():
    """Even if segmentation fails, wound-like tissue at the previous location blocks a closure suggestion."""
    seg = WoundSegmenter(None)
    img, _, _ = weekly(5.0)
    prev = analyze_image(img, seg, PPC)
    out = assess_photo(img, "needs-review:low-confidence", 0.0, True, assess(img),
                       dict(bgr=img, mask=prev["mask"], valid_area=prev["area_cm2"]))
    assert out["state"] == "inconclusive" and out["closure_status"] is None
    assert any("wound-like tissue is still visible" in n for n in out["notes"])


def test_no_previous_wound_means_no_closure():
    out = assess_photo(healed_photo(), "needs-review:low-confidence", 0.0, True, assess(healed_photo()), None)
    assert out["state"] == "inconclusive"
    assert any("no earlier photo of this wound" in n for n in out["notes"])


def test_failure_reasons_are_specific():
    q = dict(checks=[dict(key="lighting", status="poor", value="Too dark", message="Move to better light."),
                     dict(key="clarity", status="good", value="Sharp", message="")])
    r = failure_reasons("needs-review:low-confidence", 0.31, q)
    assert [x["key"] for x in r] == ["lighting", "boundary"]
    assert "31%" in r[1]["detail"] and "50%" in r[1]["detail"]
    assert [x["key"] for x in failure_reasons("needs-review:cut-off")] == ["framing"]
    assert [x["key"] for x in failure_reasons("needs-review:off-skin")] == ["invalid-mask"]
    assert [x["key"] for x in failure_reasons("needs-review:no-skin")] == ["unsuitable"]
    assert failure_reasons("opencv-auto") == []


# --------------------------------------------------------------------------- manual correction
def test_box_correction_keeps_photo_and_history(app):
    c, wid = signup(app, "m@x.io")
    img, gt, _ = weekly(5.0)
    sid = upload(c, wid, img, day=1)
    with app.app_context():
        s = db.session.get(Scan, sid)
        photo, old_mask, old_area = s.image_path, s.mask_path, s.area_cm2
    ys, xs = np.nonzero(gt)
    box = dict(roi_x=xs.min() - 40, roi_y=ys.min() - 40, roi_w=np.ptp(xs) + 80, roi_h=np.ptp(ys) + 80)

    # A box on the background is refused and changes nothing
    r = c.post(f"/scans/{sid}/correct", data=dict(mode="box", roi_x=5, roi_y=5, roi_w=120, roi_h=120), follow_redirects=True)
    assert "Nothing was changed" in r.get_data(as_text=True)
    assert state(app, sid)["history"] == 0

    r = c.post(f"/scans/{sid}/correct", data=dict(mode="box", **box), follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Recalculated from the box you drew" in page and "Manually corrected" in page and "Analysis history" in page
    s2 = state(app, sid)
    assert s2["source"] == "manual-box" and s2["history"] == 1 and s2["area"] == pytest.approx(5.0, rel=0.12)
    with app.app_context():
        s = db.session.get(Scan, sid)
        h = s.history[0]
        assert s.image_path == photo                                          # the original photo is unchanged
        assert h.kind == "auto" and h.mask_path == old_mask and h.area_cm2 == old_area
        assert s.mask_path != old_mask
        up = app.config["UPLOAD_FOLDER"]
        assert os.path.exists(os.path.join(up, old_mask)) and os.path.exists(os.path.join(up, s.mask_path))

    c.post(f"/scans/{sid}/correct", data=dict(mode="rerun"))
    s3 = state(app, sid)
    assert s3["source"] == "reanalysis" and s3["history"] == 2

    # Patients may trace the outline themselves; it is labelled as their own tracing, not a clinician's
    # and not an AI detection. A scribble enclosing almost nothing is refused and changes nothing.
    c.post(f"/scans/{sid}/correct", data=dict(mode="trace", points="[[1,1],[5,1],[5,5]]"))
    assert state(app, sid)["source"] == "reanalysis"

    # Deleting the photo removes its history files too
    with app.app_context():
        files = [x.mask_path for x in db.session.get(Scan, sid).history]
    c.post(f"/my/wounds/{wid}/delete", data=dict(confirm="DELETE"))
    with app.app_context():
        if db.session.get(Scan, sid) is None:
            assert ScanAnalysis.query.count() == 0
            assert not any(os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], f)) for f in files)


def test_clinician_traces_and_confirms_closure(app):
    c = app.test_client()
    c.post("/register", data=dict(name="Dr Rao", email="dr@x.io", password="password1", role="doctor"))
    pid = int(c.post("/patients", data=dict(mrn="M1", name="Pat")).headers["Location"].rsplit("/", 1)[-1])
    wid = int(c.post(f"/patients/{pid}", data=dict(label="Wrist")).headers["Location"].rsplit("/", 1)[-1])

    def up(img, day):
        r = c.post(f"/wounds/{wid}/scans/new", content_type="multipart/form-data", data=dict(
            image=(jpg(img), "w.jpg"), px_per_cm=str(PPC), calibrated="1", taken_at=f"2026-11-{day:02d}T09:00"))
        return int(r.headers["Location"].rsplit("/", 1)[-1])

    img, gt, _ = weekly(4.0)
    first = up(img, 1)
    closed = up(healed_photo(), 15)
    assert state(app, closed)["state"] == "possible-closure"
    page = c.get(f"/scans/{closed}").get_data(as_text=True)
    assert "Possible Wound Closure Detected" in page and "Confirm closure" in page and "Trace the edge yourself" in page

    # A traced outline is labelled as a clinician's manual correction
    cs, _ = cv2.findContours(gt, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    pts = max(cs, key=cv2.contourArea)[:, 0, :].tolist()
    c.post(f"/scans/{first}/correct", data=dict(mode="trace", points=json.dumps(pts)))
    s = state(app, first)
    assert s["source"] == "manual-trace" and s["method"] == "manual-trace" and s["area"] == pytest.approx(4.0, rel=0.05)

    r = c.post(f"/scans/{closed}/closure", data=dict(decision="confirmed", comment="Epithelialised on examination"),
               follow_redirects=True)
    assert "Closure confirmed and recorded." in r.get_data(as_text=True)
    with app.app_context():
        a = db.session.get(Scan, closed).assessment
        assert a.closure_status == "confirmed" and a.closure_reviewer_name == "Dr Rao" and a.closure_reviewed_at
        assert a.state == "possible-closure"                                  # the AI suggestion stays distinct
        w = db.session.get(Scan, closed).wound
        text = " ".join(rule_based_summary(build_snapshot(w.patient, w)))
    assert "Wound closure was confirmed by a clinician (Dr Rao)" in text
    # Re-running the analysis never overwrites the clinician's decision
    c.post(f"/scans/{closed}/correct", data=dict(mode="rerun"))
    assert state(app, closed)["closure"] == "confirmed"


# --------------------------------------------------------------------------- isolation
def test_other_patients_cannot_touch_a_photo(app):
    c, wid = signup(app, "a@x.io")
    sid = upload(c, wid, weekly(5.0)[0], day=1)
    other, _ = signup(app, "e@x.io")                                         # another patient with their own wound
    assert other.get(f"/my/scans/{sid}").status_code == 404
    assert other.post(f"/scans/{sid}/correct", data=dict(mode="rerun")).status_code == 404
    doc = app.test_client()
    doc.post("/register", data=dict(name="Dr Z", email="z@x.io", password="password1", role="doctor"))
    assert doc.post(f"/scans/{sid}/closure", data=dict(decision="confirmed")).status_code == 404
    assert state(app, sid)["history"] == 0 and state(app, sid)["closure"] is None


def test_wounds_are_tracked_separately(app):
    c, wid_a = signup(app, "w@x.io")
    upload(c, wid_a, weekly(5.0)[0], day=1)
    wid_b = add_wound(c, "Right ankle")
    sid_b = upload(c, wid_b, healed_photo(), day=8)                           # first photo of wound B
    s = state(app, sid_b)
    assert s["state"] == "inconclusive"                                        # never compared with wound A
    assert any("no earlier photo of this wound" in n for n in s["notes"])
    assert chart(c, wid_a)[0]["closures"] == []
    page = c.get(f"/my/timeline?wound={wid_b}").get_data(as_text=True)
    assert "Possible Wound Closure" not in page and "Possible closure · AI" not in page
