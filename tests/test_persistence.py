"""Records persist across refresh, logout/sign-in and server restarts, and stay private to their owner."""
import os
import tempfile
from io import BytesIO

import cv2
import pytest

from app import create_app
from scripts.synthetic import synthetic_wound


@pytest.fixture
def env():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "t.db")

    def make_app():  # a fresh app instance on the same database = a server restart
        return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{db}", UPLOAD_FOLDER=tmp, CSRF_DISABLED=True, OPENROUTER_API_KEY="")

    return make_app, tmp


def jpg(area, seed):
    img, _ = synthetic_wound(area, 60, seed=seed)
    return BytesIO(cv2.imencode(".jpg", img)[1].tobytes())


def register_wound(c):
    """First-time patient registers a wound with all onboarding fields and a first photo."""
    r = c.post("/my/welcome", data=dict(name="Kavya", location="Right heel", etiology="Diabetic foot ulcer",
                                        onset_date="2026-11-01", scaffold_start="2026-11-05",
                                        image=(jpg(8.0, 11), "w.jpg"), px_per_cm="60", calibrated="1"),
               content_type="multipart/form-data")
    assert "/my/scans/" in r.headers["Location"]


def test_registration_saved_and_restored_after_logout_and_restart(env):
    make_app, tmp = env
    c = make_app().test_client()
    c.post("/register", data=dict(name="Kavya", email="kavya@x.io", password="password1"))
    assert c.get("/my/").headers["Location"].endswith("/my/welcome")          # first-time: onboarding
    register_wound(c)
    page = c.get("/my/").get_data(as_text=True)                                # refresh
    assert "Right heel" in page and "Your Wound Journey Starts Here" not in page
    c.post("/logout")

    c2 = make_app().test_client()                                              # restart + new browser
    c2.post("/login", data=dict(email="kavya@x.io", password="password1"))
    home = c2.get("/my/")
    assert home.status_code == 200                                             # returning: no onboarding
    html = home.get_data(as_text=True)
    assert "Right heel" in html and "Collagen–alginate scaffold</dd>" in html and "05 Nov 2026" in html
    assert c2.get("/my/welcome").headers["Location"].endswith("/my/")          # never asked to register again
    assert c2.get("/scans/1/file/image").status_code == 200                    # saved photo still served
    prog = c2.get("/my/timeline").get_data(as_text=True)
    assert "Healing timeline" in prog and "Measured · confirmed scale" in prog
    with make_app().app_context():
        from app.models import Wound
        w = Wound.query.one()
        assert (w.location, w.etiology, str(w.onset_date)) == ("Right heel", "Diabetic foot ulcer", "2026-11-01")
        assert w.scans[0].image_path and os.path.exists(os.path.join(tmp, w.scans[0].image_path))
        assert w.patient.doctor.email == "kavya@x.io"                            # owned by the signed-in account


def test_patients_cannot_reach_each_others_records(env):
    make_app, _ = env
    app = make_app()
    a = app.test_client()
    a.post("/register", data=dict(name="Kavya", email="kavya@x.io", password="password1"))
    register_wound(a)
    b = app.test_client()
    b.post("/register", data=dict(name="Arun", email="arun@x.io", password="password1"))
    b.get("/my/welcome")
    def blocked(url):
        r = b.get(url)
        return r.status_code in (302, 404) and b"Right heel" not in r.data and "/scans/1" not in r.headers.get("Location", "")
    urls = ("/my/scans/1", "/scans/1/file/image", "/scans/1/file/crop", "/wounds/1/report", "/wounds/1/export.csv")
    assert all(blocked(u) for u in urls)
    b.post("/my/upload", data=dict(location="Left knee", image=(jpg(5.0, 12), "w.jpg"), px_per_cm="60"),
           content_type="multipart/form-data")                                  # Arun now has his own wound
    for url in urls:
        assert b.get(url).status_code == 404, url
    # Arun's own pages never show Kavya's data, even when asking for her wound id
    for url in ("/my/?wound=1", "/my/timeline?wound=1", "/my/upload?wound=1", "/my/wounds", "/my/reports"):
        assert "Right heel" not in b.get(url).get_data(as_text=True), url
    # and he cannot write to her wound
    assert b.post("/wounds/1/treatments", data=dict(applied_on="2026-11-10", event="reapplication")).status_code == 404
