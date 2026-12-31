"""Manual wound correction: a box drawn on the photo, an outline traced by hand, and how each is validated.

A box tells the analysis where the wound is; the wound edge must still come from the photo and pass
validation (including staying the same when the box is drawn a little larger). A traced outline is a
person confirming the edge and is labelled as such. A failed attempt changes nothing and never stores a
0 cm² area or tissue shares; physical size always needs a confirmed scale.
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
from app.analysis.progress import healing_summary
from app.analysis.segmentation import REVIEW_METHOD, WoundSegmenter, _box_crust, body_region, classical_segment
from app.analysis.tracking import failure_reasons
from app.models import Scan
from app.tracking import box_agreement

SEG = WoundSegmenter(None)
PPC = 60.0
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN20 = os.path.join(ROOT, "uploads", "6", "0eef083a7e774bfdbacabacbabfd8ea1.jpg")  # the reported failing photo


def crust_scene(shadow=False, seed=5):
    """Pale palm with a dark, low-saturation scab (reddish rim) on a dark brown table, like scan 20.
    ``shadow``: the limb darkens towards its lower edge (same skin colour, darker), as in scan 20."""
    rng = np.random.default_rng(seed)
    h, w = 900, 1200
    img = np.zeros((h, w, 3), np.float32) + np.array((22, 28, 40), np.float32)
    limb = np.zeros((h, w), np.uint8)
    cv2.ellipse(limb, (600, 380), (620, 330), 0, 0, 360, 255, -1)
    img[limb > 0] = (200, 205, 225)
    if shadow:
        f = np.clip((np.arange(h)[:, None].astype(np.float32) - 520) / 180, 0, 1) * 0.7
        img *= np.where(limb[..., None] > 0, 1 - f[..., None], 1)
    gt = np.zeros((h, w), np.uint8)
    pts = [(600 + 70 * (1 + 0.12 * np.sin(3 * a + seed) + rng.normal(0, 0.03)) * np.cos(a),
            470 + 120 * (1 + 0.12 * np.sin(3 * a + seed) + rng.normal(0, 0.03)) * np.sin(a))
           for a in np.linspace(0, 2 * np.pi, 40, endpoint=False)]
    cv2.fillPoly(gt, [np.int32(pts)], 255)
    rim = cv2.dilate(gt, np.ones((9, 9), np.uint8)) & ~cv2.erode(gt, np.ones((9, 9), np.uint8))
    img[gt > 0] = (58, 60, 72)
    img[(rim > 0) & (gt > 0)] = (55, 62, 105)
    img += rng.normal(0, 3, img.shape)
    return cv2.GaussianBlur(np.clip(img, 0, 255).astype(np.uint8), (3, 3), 0), gt, limb


def box_round(gt, pad):
    ys, xs = np.nonzero(gt)
    return (int(xs.min() - pad), int(ys.min() - pad), int(xs.max() - xs.min() + 2 * pad), int(ys.max() - ys.min() + 2 * pad))


def iou(a, b):
    return np.count_nonzero((a > 0) & (b > 0)) / max(1, np.count_nonzero((a > 0) | (b > 0)))


# --------------------------------------------------------------------------- the reported case: scan 20
needs_scan20 = pytest.mark.skipif(not os.path.exists(SCAN20), reason="scan 20 photo not present on this machine")
SCAN20_BOXES = [(520, 310, 190, 260), (540, 330, 150, 220), (480, 280, 260, 320), (560, 350, 110, 180)]


@needs_scan20
def test_scan20_root_cause_scab_was_outside_the_searched_region_and_is_now_included():
    img = cv2.imread(SCAN20)
    small = cv2.resize(img, (768, 576), interpolation=cv2.INTER_AREA)  # the classical pipeline's working size
    sroi = (348, 208, 127, 174)                                        # box (520, 310, 190, 260) at that size
    body = body_region(small, (411, 295))
    scab = (400, 270)                                                   # centre of the dark crust (x, y)
    assert body[scab[1], scab[0]] == 0          # root cause: the crust was treated as background, so it could never be found
    assert _box_crust(cv2.GaussianBlur(small, (5, 5), 0), body, sroi)[scab[1], scab[0]] == 255   # now searched


@needs_scan20
@pytest.mark.parametrize("roi", SCAN20_BOXES)
def test_scan20_box_finds_wound_but_uncertain_edge_is_refused_with_a_true_reason(roi):
    img = cv2.imread(SCAN20)
    mask, method, conf, reason = classical_segment(img, roi, detailed=True)
    # Before: an empty mask, reported as "Separation from the surrounding skin was 0%". Now the scab is found
    # (real separation, well above 0) but only its dark core: the reddish rim and darkest crust merge into
    # shadow, so the full boundary is uncertain and nothing is measured.
    assert reason == "edge-unclear" and conf > 0.3 and not mask.any()
    r = analyze_image(img, SEG, 40.0, roi)
    assert r["area_cm2"] is None and r["granulation_pct"] is None      # no 0 cm², no tissue shares
    text = " ".join(x["detail"] for x in failure_reasons(method, conf, None, boxed=True))
    assert "0%" not in text and "merges into neighbouring tissue or shadow" in text


@needs_scan20
def test_scan20_oversized_box_gets_its_own_reason():
    img = cv2.imread(SCAN20)
    assert classical_segment(img, (400, 200, 450, 450), detailed=True)[3] == "box-loose"


# --------------------------------------------------------------------------- representative images
@pytest.mark.parametrize("shadow", [False, True])
@pytest.mark.parametrize("pad", [25, 60, 100])
def test_dark_crust_inside_box_is_outlined_accurately(shadow, pad):
    img, gt, _ = crust_scene(shadow)
    mask, method, conf, reason = classical_segment(img, box_round(gt, pad), detailed=True)
    assert reason is None and method == "opencv-roi"
    assert iou(mask, gt) > 0.9                                          # outline follows the real edge
    ys, xs = np.nonzero(mask)
    gy, gx = np.nonzero(gt)                                             # mapped back to full-resolution coordinates
    assert abs(xs.mean() - gx.mean()) < 3 and abs(ys.mean() - gy.mean()) < 3


def test_box_outline_is_consistent_when_box_is_drawn_larger():
    img, gt, _ = crust_scene(True)
    roi = box_round(gt, 30)
    mask = classical_segment(img, roi, detailed=True)[0]
    agree, ious = box_agreement(img, SEG, roi, mask)
    assert agree is not None and agree > 0.9 and len(ious) == 2


def test_box_agreement_rejects_an_edge_that_moves_with_the_box():
    class Drifting:  # an "edge" that grows with the box, like a lighting gradient would
        def segment_detailed(self, bgr, roi):
            x, y, w, h = roi
            m = np.zeros(bgr.shape[:2], np.uint8)
            m[y + h // 4 : y + 3 * h // 4, x + w // 4 : x + 3 * w // 4] = 255
            return m, "opencv-roi", 0.5, None

    img = np.zeros((600, 800, 3), np.uint8)
    roi = (300, 200, 100, 100)
    first = Drifting().segment_detailed(img, roi)[0]
    agree, _ = box_agreement(img, Drifting(), roi, first)
    assert agree < 0.75


@pytest.mark.parametrize("roi_of", ["table", "dark-object", "healthy-skin"])
def test_box_without_a_wound_is_refused_not_measured(roi_of):
    img, gt, limb = crust_scene(True)
    if roi_of == "dark-object":  # a black phone on the table touching nothing but the table
        cv2.rectangle(img, (40, 780), (260, 880), (12, 12, 14), -1)
    roi = {"table": (900, 760, 250, 120), "dark-object": (20, 760, 260, 130), "healthy-skin": (250, 150, 200, 180)}[roi_of]
    mask, method, conf, reason = classical_segment(img, roi, detailed=True)
    assert reason is not None and method.startswith(REVIEW_METHOD) and not mask.any()
    assert analyze_image(img, SEG, PPC, roi)["area_cm2"] is None


def test_failed_detection_never_enters_the_healing_summary():
    from types import SimpleNamespace as NS
    from datetime import datetime

    good = NS(id=1, area_cm2=4.0, perimeter_cm=8.0, method="opencv-auto", taken_at=datetime(2026, 11, 1),
              granulation_pct=50, slough_pct=10, necrotic_pct=0, excluded_from_tracking=False)
    failed_old = NS(id=2, area_cm2=0.0, perimeter_cm=0.0, method="needs-review:low-confidence",
                    taken_at=datetime(2026, 11, 8), granulation_pct=0, slough_pct=0, necrotic_pct=0, excluded_from_tracking=False)
    failed_new = NS(id=3, area_cm2=None, perimeter_cm=None, method="needs-review:edge-unclear",
                    taken_at=datetime(2026, 11, 15), granulation_pct=None, slough_pct=None, necrotic_pct=None,
                    excluded_from_tracking=False)
    s = healing_summary([good, failed_old, failed_new], [])
    assert [p["scan_id"] for p in s["series"]] == [1] and s["par"] == 0.0   # never "100 % closed"


def test_separation_quoted_only_when_measured_and_with_the_threshold_applied():
    auto = failure_reasons(f"{REVIEW_METHOD}:low-confidence", 0.43, None)[0]["detail"]
    boxed = failure_reasons(f"{REVIEW_METHOD}:low-confidence", 0.1, None, boxed=True)[0]["detail"]
    none = failure_reasons(f"{REVIEW_METHOD}:low-confidence", 0.0, None, boxed=True)[0]["detail"]
    assert "was 43%; at least 50%" in auto and "was 10%; at least 15%" in boxed and "%" not in none


# --------------------------------------------------------------------------- the workflow over HTTP
@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="")


def signup(app, email):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat", email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Right palm", etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def upload(c, wid, img, day, calibrated=False):
    marks = [dict(roi=None, ppc=PPC if calibrated else None, calibrated=calibrated)]
    r = c.post(f"/my/upload?wound={wid}", content_type="multipart/form-data", data=dict(
        image=[(BytesIO(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()), "w.jpg")],
        px_per_cm=str(PPC), calibrated="1" if calibrated else "", taken_at=f"2026-11-{day:02d}T09:00",
        photo_marks=json.dumps(marks)))
    assert r.status_code == 302
    return int(r.headers["Location"].rstrip("/").rsplit("/", 1)[-1])


def get(app, sid):
    with app.app_context():
        s = db.session.get(Scan, sid)
        return dict(area=s.area_cm2, method=s.method, calibrated=s.calibrated, history=len(s.history),
                    source=s.assessment.source if s.assessment else None, gran=s.granulation_pct, mask=s.mask_path,
                    measured=s.measured)


def _chart_from_backend(app, wid):
    """The measurement-graph data the backend still builds (kept for clinical use and reports; the patient
    Healing Progress page no longer draws a physical-measurement graph). None when there are no valid points."""
    from app.models import Wound as _W
    from app.portal import _chart_data, _measured_progress
    with app.test_request_context():
        w = db.session.get(_W, wid)
        d = json.loads(app.json.dumps(_chart_data(w, _measured_progress(w)["valid"])))
    return d if d["points"] else None


def chart_points(c, wid):
    d = _chart_from_backend(c.application, wid)
    return [p["id"] for p in d["points"]] if d else []


def test_box_correction_succeeds_persists_and_graphs_only_after_scale(app):
    c, wid = signup(app, "box@x.io")
    img, gt, _ = crust_scene(True)
    sid = upload(c, wid, img, 1)                                         # automatic analysis first, no scale
    before = get(app, sid)
    roi = box_round(gt, 40)
    r = c.post(f"/scans/{sid}/correct", data=dict(mode="box", roi_x=roi[0], roi_y=roi[1], roi_w=roi[2], roi_h=roi[3]),
               follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "the AI found the wound edge inside it" in page and "Please check the outline" in page
    after = get(app, sid)
    assert after["source"] == "manual-box" and after["method"] == "opencv-roi" and after["history"] == before["history"] + 1
    assert after["area"] and after["area"] > 0 and not after["measured"]  # outline found, but no confirmed scale
    assert sid not in chart_points(c, wid)                               # no graph point without a scale
    # Physical calibration is a separate step: confirm a ruler line of 2 cm = 120 px on the photo.
    c.post(f"/scans/{sid}/scale", data=dict(x1="100", y1="850", x2="220", y2="850", cm="2", confirmed="1",
                                            source="manual-ruler"))
    cal = get(app, sid)
    assert cal["calibrated"] and cal["measured"]
    assert cal["area"] == pytest.approx(np.count_nonzero(gt) / PPC ** 2, rel=0.12)
    assert sid in chart_points(c, wid)


def test_box_correction_failure_changes_nothing_and_explains_why(app):
    c, wid = signup(app, "fail@x.io")
    img, gt, _ = crust_scene(True)
    sid = upload(c, wid, img, 1)
    before = get(app, sid)
    r = c.post(f"/scans/{sid}/correct", data=dict(mode="box", roi_x=900, roi_y=760, roi_w=250, roi_h=120),
               follow_redirects=True)                                     # a box on the table
    page = r.get_data(as_text=True)
    assert "Nothing was changed" in page and "Separation from the surrounding skin was 0%" not in page
    assert get(app, sid) == before                                        # previous analysis kept as it was


def test_patient_traced_outline_is_labelled_and_needs_a_scale(app):
    c, wid = signup(app, "trace@x.io")
    img, gt, _ = crust_scene(True)
    sid = upload(c, wid, img, 1)
    cs, _ = cv2.findContours(gt, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    pts = max(cs, key=cv2.contourArea)[:, 0, :].tolist()
    r = c.post(f"/scans/{sid}/correct", data=dict(mode="trace", points=json.dumps(pts)), follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "traced by hand, not detected by the AI" in page
    s = get(app, sid)
    assert s["source"] == "patient-trace" and s["method"] == "manual-trace" and not s["measured"]
    assert "traced by the patient" in c.get(f"/my/scans/{sid}").get_data(as_text=True)
    assert sid not in chart_points(c, wid)
    # A trace covering most of the photo is refused.
    big = [[5, 5], [1195, 5], [1195, 895], [5, 895]]
    c.post(f"/scans/{sid}/correct", data=dict(mode="trace", points=json.dumps(big)))
    assert get(app, sid)["history"] == s["history"]


def test_other_patients_cannot_correct_or_trace(app):
    c, wid = signup(app, "own@x.io")
    img, gt, _ = crust_scene(False)
    sid = upload(c, wid, img, 1)
    before = get(app, sid)
    other, _ = signup(app, "other@x.io")
    roi = box_round(gt, 40)
    assert other.post(f"/scans/{sid}/correct", data=dict(mode="box", roi_x=roi[0], roi_y=roi[1], roi_w=roi[2],
                                                          roi_h=roi[3])).status_code == 404
    assert other.post(f"/scans/{sid}/correct", data=dict(mode="trace", points="[[1,1],[300,1],[300,300]]")).status_code == 404
    assert other.post(f"/scans/{sid}/correct", data=dict(mode="rerun")).status_code == 404
    assert get(app, sid) == before


@pytest.mark.parametrize("tone", ["light", "medium"])
def test_loose_box_never_turns_healthy_skin_into_wound_area(tone):
    """Pre-existing gap: with a loose box the outline could take in a large sweep of healthy skin around a
    strongly coloured wound (about 8x its area) and still pass, because the separation score is an average.
    The share of the outline that is clearly wound-like is now checked directly."""
    from tests.scenes import add_ruler, scene

    img, gt, _ = scene(tone=tone, area=5.0, landmarks=True, seed=3)
    img = add_ruler(img, PPC)
    for pad, ok in ((40, True), (140, True), (220, False)):
        mask, method, conf, reason = classical_segment(img, box_round(gt, pad), detailed=True)
        if ok:
            assert reason is None and iou(mask, gt) > 0.9
        else:
            assert reason == "mostly-skin" and not mask.any()            # refused, not measured at 8x
