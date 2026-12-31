"""Smart photo quality checks: clear, blurry, dark, overexposed and low-resolution photos."""
import os
import tempfile
from io import BytesIO

import cv2
import numpy as np
import pytest

from app import create_app
from app.analysis.quality import assess, blur_score, check_visibility
from scripts.synthetic import synthetic_wound


@pytest.fixture(scope="module")
def clear():
    img, _ = synthetic_wound(6.0, 60, seed=7)
    return img


def statuses(result):
    return {c["key"]: c["status"] for c in result["checks"]}


def test_clear_photo_is_ready(clear):
    r = assess(clear)
    st = statuses(r)
    assert st["clarity"] == "good" and st["lighting"] == "good" and st["resolution"] == "good"
    assert r["ready"] and r["overall"] == "good"
    assert r["width"] == clear.shape[1] and r["height"] == clear.shape[0]
    assert "ready for further processing" in r["recommendations"][0]


def test_wound_visibility_is_pending_not_faked(clear):
    st = statuses(assess(clear))
    assert st["visibility"] == "pending"  # no validated detector is configured


def test_visibility_rules_with_a_detector(clear):
    h, w = clear.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    cv2.circle(mask, (w // 2, h // 2), min(h, w) // 6, 255, -1)
    assert check_visibility(clear, lambda img: (mask, 0.9))["status"] == "good"
    tiny = np.zeros_like(mask); tiny[h // 2, w // 2] = 255
    assert check_visibility(clear, lambda img: (tiny, 0.9))["status"] == "warn"
    edge = np.zeros_like(mask); edge[:, : w // 4] = 255
    assert check_visibility(clear, lambda img: (edge, 0.9))["value"] == "May be cut off"
    assert check_visibility(clear, lambda img: (mask, 0.2))["status"] == "pending"  # low confidence


def test_blurry_photo(clear):
    r = assess(cv2.GaussianBlur(clear, (0, 0), 6))
    assert statuses(r)["clarity"] == "poor" and not r["ready"]
    assert any("blurry" in t.lower() for t in r["recommendations"])
    assert blur_score(cv2.cvtColor(cv2.GaussianBlur(clear, (0, 0), 3), cv2.COLOR_BGR2GRAY)) > \
        blur_score(cv2.cvtColor(clear, cv2.COLOR_BGR2GRAY))


def test_dark_photo(clear):
    r = assess((clear * 0.3).astype(np.uint8))
    lighting = next(c for c in r["checks"] if c["key"] == "lighting")
    assert lighting["status"] == "poor" and lighting["value"] == "Too dark" and not r["ready"]
    assert any("too dark" in t.lower() for t in r["recommendations"])


def test_overexposed_photo(clear):
    r = assess(np.clip(clear.astype(int) * 1.9 + 40, 0, 255).astype(np.uint8))
    lighting = next(c for c in r["checks"] if c["key"] == "lighting")
    assert lighting["status"] == "poor" and lighting["value"] == "Overexposed"


def test_low_resolution_photo(clear):
    small = cv2.resize(clear, (400, 300), interpolation=cv2.INTER_AREA)
    r = assess(small)
    res = next(c for c in r["checks"] if c["key"] == "resolution")
    assert res["status"] == "poor" and res["value"] == "400 × 300 px" and not r["ready"]
    mid = cv2.resize(clear, (800, 600), interpolation=cv2.INTER_AREA)
    assert next(c for c in assess(mid)["checks"] if c["key"] == "resolution")["status"] == "warn"


def test_quality_endpoint_checks_without_storing(clear):
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    c = app.test_client()
    jpg = cv2.imencode(".jpg", clear)[1].tobytes()
    # login required
    r = c.post("/photo-quality", data={"image": (BytesIO(jpg), "w.jpg")}, content_type="multipart/form-data")
    assert r.status_code in (302, 401)
    c.post("/register", data=dict(name="Q", email="q@x.io", password="password1"))
    before = set(os.listdir(tmp))
    r = c.post("/photo-quality", data={"image": (BytesIO(jpg), "w.jpg")}, content_type="multipart/form-data")
    assert r.status_code == 200
    data = r.get_json()
    assert data["ready"] and {x["key"] for x in data["checks"]} == {"clarity", "lighting", "resolution", "visibility"}
    assert set(os.listdir(tmp)) == before  # nothing written to the upload folder
    bad = c.post("/photo-quality", data={"image": (BytesIO(b"not an image"), "x.jpg")}, content_type="multipart/form-data")
    assert bad.status_code == 400 and "error" in bad.get_json()
