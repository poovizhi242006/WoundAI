"""Patient sidebar: every item links to a working page, the right item is active, nothing is invented."""
import os
import re
import tempfile
from io import BytesIO

import cv2
import pytest

from app import create_app
from scripts.synthetic import synthetic_wound

ITEMS = {  # label -> path
    "My Dashboard": "/my/", "My Profile": "/my/profile", "My Wounds": "/my/wounds",
    "Upload Wound Photo": "/my/upload", "Healing Progress": "/my/timeline",
    "Treatment Tracker": "/my/treatments", "Daily Wound Journal": "/my/journal",
    "Medical Reports": "/my/reports", "Care Reminders": "/my/reminders",
    "Notifications": "/my/notifications",
    "Settings": "/my/settings", "Help & Support": "/my/help",
}


@pytest.fixture
def client():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    return app.test_client()


def active_items(html):
    return re.findall(r'class="on" aria-current=page>\s*<svg.*?</svg><span>([^<]+)</span>', html, re.S)


def test_sidebar_before_wound_setup(client):
    client.post("/register", data=dict(name="Nia", email="nia@x.io", password="password1"))
    page = client.get("/my/profile").get_data(as_text=True)
    for group in ("Main", "Wound care", "Account"):
        assert f">{group}</p>" in page
    assert ">AI assistance</p>" not in page                     # its only item, Notifications, moved to Account
    labels = re.findall(r"<span>([^<]+)</span>", page.split(">Account</p>", 1)[1].split("</nav>", 1)[0])
    assert labels == ["Settings", "Notifications", "Help &amp; Support", "Sign Out"]
    for label in ITEMS:
        assert f"<span>{label.replace('&', '&amp;')}</span>" in page
    assert "<span>Sign Out</span>" in page
    # new pages work without a wound and show empty states, not made-up data
    for path in ("/my/wounds", "/my/treatments", "/my/reports", "/my/assistant", "/my/journal", "/my/help"):
        r = client.get(path)
        assert r.status_code == 200, path
    assert "Your Wound Records Start Here" in client.get("/my/wounds").get_data(as_text=True)
    assert "No check-ins yet" in client.get("/my/assistant").get_data(as_text=True)


def test_every_item_opens_and_is_highlighted(client):
    client.post("/register", data=dict(name="Ola", email="ola@x.io", password="password1"))
    client.post("/my/welcome", data=dict(name="Ola", location="Left heel"), content_type="multipart/form-data")
    img, _ = synthetic_wound(6.0, 60, seed=3)
    client.post("/my/upload", data=dict(image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"), px_per_cm="60"),
                content_type="multipart/form-data")
    for label, path in ITEMS.items():
        r = client.get(path)
        assert r.status_code == 200, path
        assert active_items(r.get_data(as_text=True)) == [label.replace("&", "&amp;")], path
    # Dashboard stays the default landing page and its active item
    assert client.get("/login").status_code in (200, 302)
    assert active_items(client.get("/my/").get_data(as_text=True)) == ["My Dashboard"]
    # real data on the new pages
    assert "Left heel wound" in client.get("/my/wounds").get_data(as_text=True)
    reports = client.get("/my/reports").get_data(as_text=True)
    assert "/wounds/1/report" in reports and "/wounds/1/export.csv" in reports
    assert client.get("/wounds/1/report").status_code == 200
    journal = client.get("/my/journal").get_data(as_text=True)
    assert "Coming soon" not in journal and "Every day tells a part of your healing journey." in journal
    # sign out from the sidebar
    client.post("/logout")
    assert client.get("/my/").status_code == 302


def test_clinician_is_not_shown_patient_pages(client):
    client.post("/register", data=dict(name="Dr Y", email="y@x.io", password="password1", role="doctor"))
    assert client.get("/my/wounds").status_code == 302
    assert client.get("/my/settings").status_code == 302
