"""Patient dashboard sections: real counts, treatment, activity, reminders and empty states."""
import os
import re
import tempfile
from io import BytesIO

import cv2
import pytest

from app import create_app
from scripts.synthetic import synthetic_wound


@pytest.fixture
def client():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    c = app.test_client()
    c.post("/register", data=dict(name="Mira Shah", email="mira@x.io", password="password1"))
    c.post("/my/welcome", data=dict(name="Mira Shah", location="Left heel"), content_type="multipart/form-data")
    return c


def upload(c, area, day, calibrated=True, seed=1):
    img, _ = synthetic_wound(area, 60, seed=seed)
    return c.post("/my/upload", data=dict(image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"), px_per_cm="60",
                                          calibrated="1" if calibrated else "0", taken_at=f"2026-02-{day:02d}T09:00"),
                  content_type="multipart/form-data")


def fact(html, label):
    m = re.search(rf"<span>{label}</span><b>(\d+)</b>", html)
    return int(m.group(1)) if m else None


def test_empty_dashboard_has_honest_empty_states(client):
    html = client.get("/my/").get_data(as_text=True)
    assert "Good " in html and "Mira" in html and "Mira Shah" in html          # greeting + profile shortcut
    assert 'href="/my/notifications"' in html and 'href="/my/profile"' in html
    assert fact(html, "Registered wounds") == 1 and fact(html, "Active wounds") == 1
    assert fact(html, "Images uploaded") == 0 and fact(html, "Completed analyses") == 0
    assert "No treatment recorded" in html and "Collagen–alginate</dd>" not in html  # nothing assumed
    assert "No dressing changes or appointments scheduled" in html
    assert "Wound registered" in html                                            # activity from real records


def test_deleting_every_photo_returns_to_the_no_photo_dashboard(client):
    upload(client, 9.0, 1, seed=3)
    upload(client, 6.0, 8, seed=4)
    for sid in (1, 2):
        assert client.post(f"/my/scans/{sid}/delete").status_code == 302
    html = client.get("/my/").get_data(as_text=True)
    assert "Capture Your Baseline Photo" in html and "Latest check-in" not in html
    assert fact(html, "Images uploaded") == 0 and fact(html, "Registered wounds") == 1


def test_populated_dashboard_sections(client):
    upload(client, 9.0, 1, seed=3)
    upload(client, 6.0, 8, seed=4)
    client.post("/wounds/1/treatments", data=dict(applied_on="2026-02-02", event="application",
                                                  product="Collagen–alginate scaffold", notes="First dressing"))
    client.post("/wounds/1/treatments", data=dict(applied_on="2026-02-09", event="reapplication",
                                                  product="Collagen–alginate scaffold"))
    html = client.get("/my/").get_data(as_text=True)
    assert fact(html, "Images uploaded") == 2 and fact(html, "Completed analyses") == 2
    # latest check-in
    assert "Latest check-in" in html and "View details" in html and "Upload new photo" in html
    assert 'data-lightbox="/scans/2/file/image"' in html
    # healing overview with comparable (calibrated) photos; details live on Healing Progress
    assert "smaller since week 1" in html and 'href="/my/timeline' in html
    assert "Measurement history" not in html and "Initial vs. latest" not in html
    prog = client.get("/my/timeline").get_data(as_text=True)
    assert "Visual healing trend" in prog and "Healing timeline" in prog
    assert "Physical measurement trend" not in prog and "Initial wound area" not in prog   # no physical UI for patients
    assert 'data-lightbox="/scans/1/file/image"' in prog and "Scan 1 · " in prog
    assert "Previous analysis results" in prog and "Progress insights" in prog
    # AI insights: real status only (AI is off in tests)
    assert "Segmentation" in html and "Image quality" in html and "AI review is off" in html
    # treatment overview from records
    assert "Collagen–alginate scaffold</dd>" in html and "1 recorded" in html and "Reapplication · 09 Feb 2026" in html
    # activity: uploads and treatment entries
    assert "Photo uploaded" in html and "Treatment logged: reapplication" in html
    # every dashboard link resolves
    for href in set(re.findall(r'href="(/(?:my|wounds|scans)[^"#]*)', html)):
        assert client.get(href.replace("&amp;", "&")).status_code == 200, href


def test_uncalibrated_photos_show_no_percentages(client):
    upload(client, 9.0, 1, calibrated=False, seed=3)
    upload(client, 6.0, 8, calibrated=False, seed=4)
    html = client.get("/my/").get_data(as_text=True)
    assert "smaller since week 1" not in html and "% total" not in html and "On track" not in html
    assert "Needs two calibrated photos" in html and "Visual progress tracked" in html and "smaller since" not in html
    prog = client.get("/my/timeline").get_data(as_text=True)
    # Healing Progress plots ruler-calibrated measurements only: no valid points, so no graph at all
    assert 'id="progressData"' not in prog and 'id="hpChartData"' not in prog
    # ...but the visual healing trend is drawn from the two analysed photos, with no ruler needed
    assert '<path d="M' in prog.split('id="visualTrend"')[1].split("</section>")[0]
    assert "Needs two valid measurements" not in prog and "Physical measurement unavailable" not in prog and "ruler or sticker" not in prog
    assert "% smaller" not in prog


def test_single_photo_comparison_locked(client):
    upload(client, 9.0, 1, seed=3)
    assert "Baseline set" in client.get("/my/").get_data(as_text=True)
    assert "Comparison unlocks after your 2nd photo" in client.get("/my/timeline").get_data(as_text=True)


def test_three_sidebar_pages_are_independent_without_a_wound():
    """A registered patient with no wound: Dashboard, Upload and Healing Progress are three different pages."""
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    c = app.test_client()
    c.post("/register", data=dict(name="Ravi Kumar", email="ravi@x.io", password="password1"))
    c.get("/my/profile")  # creates the patient record, as a Google sign-in + profile visit does
    pages = {path: c.get(path) for path in ("/my/", "/my/upload", "/my/timeline")}
    assert all(r.status_code == 200 for r in pages.values())                    # no redirect to the setup form
    titles = {path: re.search(r"<title>(.*?) ·", r.get_data(as_text=True)).group(1) for path, r in pages.items()}
    assert titles == {"/my/": "My Dashboard", "/my/upload": "Upload photo", "/my/timeline": "Healing Progress"}
    dash = pages["/my/"].get_data(as_text=True)
    assert "Your Wound Journey Starts Here" in dash and 'name="location"' not in dash      # overview, not the registration form
    up = pages["/my/upload"].get_data(as_text=True)
    assert 'id="steps"' in up and 'id="qualityPanel"' in up and 'name="location"' in up
    assert "No wound registered yet" in pages["/my/timeline"].get_data(as_text=True)
    # first upload registers the wound with its photo
    img, _ = synthetic_wound(7.0, 60, seed=5)
    r = c.post("/my/upload", data=dict(location="Left ankle", etiology="", image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"),
                                       px_per_cm="60", calibrated="1"), content_type="multipart/form-data")
    assert "/my/scans/" in r.headers["Location"]
    assert "Left ankle wound" in c.get("/my/").get_data(as_text=True)
    # an upload without a location is refused and nothing is created
    c2 = app.test_client()
    c2.post("/register", data=dict(name="Lee", email="lee@x.io", password="password1"))
    r = c2.post("/my/upload", data=dict(image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"), px_per_cm="60"),
                content_type="multipart/form-data")
    assert r.status_code == 302 and "No wound registered yet" in c2.get("/my/timeline").get_data(as_text=True)
