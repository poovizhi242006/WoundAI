import os
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from app.analysis import analyze_image
from app.analysis.measurement import measure
from app.analysis.progress import healing_summary
from app.analysis.segmentation import WoundSegmenter
from scripts.synthetic import synthetic_wound

PPC = 60.0


def iou(a, b):
    a, b = a > 0, b > 0
    return (a & b).sum() / max(1, (a | b).sum())


def test_measure_circle():
    import cv2
    mask = np.zeros((600, 600), np.uint8)
    cv2.circle(mask, (300, 300), 120, 255, -1)  # r = 2 cm at 60 px/cm -> 12.57 cm²
    m = measure(mask, PPC)
    assert m["area_cm2"] == pytest.approx(np.pi * 4, rel=0.02)
    assert m["perimeter_cm"] == pytest.approx(2 * np.pi * 2, rel=0.05)
    assert m["length_cm"] == pytest.approx(4, rel=0.03)


@pytest.mark.parametrize("area,seed", [(12.0, 0), (6.0, 1), (2.5, 2)])
def test_auto_segmentation_matches_ground_truth(area, seed):
    img, gt = synthetic_wound(area, PPC, seed=seed)
    r = analyze_image(img, WoundSegmenter(None), PPC)
    assert iou(r["mask"], gt) > 0.85
    assert r["area_cm2"] == pytest.approx(area, rel=0.12)
    assert r["granulation_pct"] > 40


def test_roi_segmentation():
    img, gt = synthetic_wound(5.0, PPC, seed=4)
    ys, xs = np.nonzero(gt)
    roi = (xs.min() - 40, ys.min() - 40, np.ptp(xs) + 80, np.ptp(ys) + 80)
    r = analyze_image(img, WoundSegmenter(None), PPC, roi=roi)
    assert r["method"] == "opencv-roi"
    assert iou(r["mask"], gt) > 0.85


def _scan(i, day, area, perim):
    return SimpleNamespace(id=i, taken_at=datetime(2026, 1, 1) + timedelta(days=day), area_cm2=area,
                           perimeter_cm=perim, granulation_pct=70, slough_pct=20, necrotic_pct=5)


def test_healing_summary_metrics():
    scans = [_scan(1, 0, 10, 12), _scan(2, 14, 7, 10), _scan(3, 28, 5, 8.5), _scan(4, 35, 4, 7.5)]
    tx = [SimpleNamespace(applied_on=date(2026, 1, 1), event="application", infection_signs=False),
          SimpleNamespace(applied_on=date(2026, 1, 15), event="reapplication", infection_signs=False)]
    s = healing_summary(scans, tx)
    assert s["par"] == pytest.approx(60.0)
    assert s["par_4wk"] == pytest.approx(50.0)
    assert s["on_track_4wk"] is True
    assert s["trend"] == "improving"
    assert s["gilman_cm_per_day"] == pytest.approx(6 / 9.75 / 35, rel=1e-2)
    assert "projected_closure" in s
    assert len(s["intervals"]) == 2 and s["intervals"][0]["end_area"] == 7


def test_deteriorating_alert():
    scans = [_scan(1, 0, 5, 8), _scan(2, 7, 6, 9)]
    s = healing_summary(scans, [])
    assert s["trend"] == "deteriorating"
    assert any(level == "critical" for level, _ in s["alerts"])


def test_web_flow():
    """Register, add patient + wound, upload a photo, view pages and report."""
    import cv2
    from app import create_app

    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, TESTING=True)
    c = app.test_client()
    assert c.post("/register", data=dict(name="Dr T", email="t@x.io", password="password1", role="doctor")).status_code == 302
    r = c.post("/patients", data=dict(mrn="M1", name="Pat One"))
    pid = int(r.headers["Location"].rsplit("/", 1)[-1])
    r = c.post(f"/patients/{pid}", data=dict(label="Left heel", etiology="Diabetic foot ulcer"))
    wid = int(r.headers["Location"].rsplit("/", 1)[-1])
    c.post(f"/wounds/{wid}/treatments", data=dict(applied_on="2026-01-01", event="application", collagen_pct="90"))
    for i, a in enumerate([8.0, 6.0, 4.5]):
        img, _ = synthetic_wound(a, PPC, seed=10 + i)
        ok, buf = cv2.imencode(".jpg", img)
        from io import BytesIO
        r = c.post(f"/wounds/{wid}/scans/new", data=dict(
            image=(BytesIO(buf.tobytes()), "w.jpg"), px_per_cm=str(PPC), taken_at=f"2026-01-{1 + 7 * i:02d}T10:00"),
            content_type="multipart/form-data")
        assert r.status_code == 302 and "/scans/" in r.headers["Location"]
    for url in ["/", f"/wounds/{wid}", f"/wounds/{wid}/report", f"/patients/{pid}", "/scans/1", "/scans/1/file/overlay"]:
        assert c.get(url).status_code == 200, url
    data = c.get(f"/api/wounds/{wid}/progress").get_json()
    assert data["n_scans"] == 3 and data["par"] > 30
    assert c.get(f"/wounds/{wid}/export.csv").data.count(b"\n") == 4
    # another user cannot see this wound
    c.post("/logout")
    c.post("/register", data=dict(name="Other", email="o@x.io", password="password1", role="doctor"))
    assert c.get(f"/wounds/{wid}").status_code == 404
