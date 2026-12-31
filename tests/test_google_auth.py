import os
import tempfile

import pytest

from app import auth, create_app
from app.models import User


@pytest.fixture
def client():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True)
    return app, app.test_client()


def claims(**kw):
    base = {"user_id": "uid-123", "email": "Doc@Example.com", "email_verified": True, "name": "Dr Google",
            "firebase": {"sign_in_provider": "google.com"}}
    base.update(kw)
    return base


def test_login_page_shows_google_button(client):
    _, c = client
    html = c.get("/login").get_data(as_text=True)
    assert "Continue with Google" in html and "firebase-auth.js" in html
    assert "Continue with Google" in c.get("/register").get_data(as_text=True)


def test_google_creates_user_and_logs_in(client, monkeypatch):
    app, c = client
    monkeypatch.setattr(auth, "verify_firebase_id_token", lambda t: claims())
    r = c.post("/auth/google", json={"id_token": "tok", "next": "/patients"})
    assert r.status_code == 200 and r.get_json()["redirect"] == "/patients"
    assert c.get("/").headers["Location"].endswith("/my/")  # session established; patients go to the portal
    with app.app_context():
        u = User.query.filter_by(email="doc@example.com").one()
        assert u.firebase_uid == "uid-123" and u.name == "Dr Google" and u.role == "patient"
    # second sign-in reuses the same account
    c.post("/logout")
    c.post("/auth/google", json={"id_token": "tok"})
    with app.app_context():
        assert User.query.count() == 1


def test_google_links_existing_password_account(client, monkeypatch):
    app, c = client
    c.post("/register", data=dict(name="Existing", email="doc@example.com", password="password1"))
    c.post("/logout")
    monkeypatch.setattr(auth, "verify_firebase_id_token", lambda t: claims())
    assert c.post("/auth/google", json={"id_token": "tok", "next": "//evil.com"}).get_json()["redirect"] == "/"
    with app.app_context():
        u = User.query.one()
        assert u.name == "Existing" and u.firebase_uid == "uid-123"


@pytest.mark.parametrize("bad", [
    {"email_verified": False},
    {"firebase": {"sign_in_provider": "password"}},
    {"email": ""},
])
def test_google_rejects_unverified_or_non_google(client, monkeypatch, bad):
    _, c = client
    monkeypatch.setattr(auth, "verify_firebase_id_token", lambda t: claims(**bad))
    assert c.post("/auth/google", json={"id_token": "tok"}).status_code == 401
    assert c.get("/").status_code == 302  # not logged in


def test_google_rejects_invalid_token(client):
    _, c = client
    assert c.post("/auth/google", json={"id_token": "not-a-real-token"}).status_code == 401
    assert c.post("/auth/google", json={}).status_code == 400
