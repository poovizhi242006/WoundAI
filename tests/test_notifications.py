"""Notification centre: notifications only for events that happened, read/unread/delete/clear, filters and search
markup, navigation to the related record, duplicate prevention, Care Reminder integration (Settings respected),
patient isolation, the sidebar badge and both themes."""
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta
from io import BytesIO

import cv2
import pytest

from app import create_app, db
from app.models import CareReminder, Notification, Patient, Scan, User, UserPreference
from scripts.synthetic import synthetic_wound

FETCH = {"X-Requested-With": "fetch"}


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)


def signup(app, email, name="Pat Example"):
    c = app.test_client()
    c.post("/register", data=dict(name=name, email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Left heel", etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def upload(c, wid, calibrated=True, seed=3, day=1):
    img, _ = synthetic_wound(2.5, 60, seed=seed)
    data = dict(image=[(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "a.jpg")], px_per_cm="60",
                calibrated="1" if calibrated else "", taken_at=f"2026-11-{day:02d}T09:00",
                photo_marks=json.dumps([dict(roi=None, ppc=60, calibrated=calibrated)]))
    r = c.post(f"/my/upload?wound={wid}", data=data, content_type="multipart/form-data")
    assert r.status_code == 302


def notes(app, email, **filters):
    with app.app_context():
        u = User.query.filter_by(email=email).one()
        q = Notification.query.filter_by(user_id=u.id, deleted_at=None, **filters)
        return [(n.event, n.title, n.priority, n.category, n.read_at is not None, n.action_url) for n in
                q.order_by(Notification.id)]


def events(app, email):
    return [e for e, *_ in notes(app, email)]


def nid(app, email, event):
    with app.app_context():
        u = User.query.filter_by(email=email).one()
        return Notification.query.filter_by(user_id=u.id, event=event).order_by(Notification.id.desc()).first().id


# --------------------------------------------------------------------------- creation from real events
def test_account_events_welcome_sign_in_and_failed_password(app):
    c, _ = signup(app, "a@x.org")
    assert events(app, "a@x.org") == ["welcome"]
    c.post("/logout")
    for _ in range(2):  # two wrong passwords in the same hour: one notification
        app.test_client().post("/login", data=dict(email="a@x.org", password="wrong-one"))
    app.test_client().post("/login", data=dict(email="a@x.org", password="password1"))
    ev = notes(app, "a@x.org", category="account")
    kinds = [e[0] for e in ev]
    assert kinds.count("sign_in_failed") == 1 and kinds.count("sign_in") == 1
    failed = next(e for e in ev if e[0] == "sign_in_failed")
    assert failed[2] == "important" and "wrong password" in failed[1].lower() or "Unsuccessful" in failed[1]
    # unknown e-mail: nothing is created for anybody
    app.test_client().post("/login", data=dict(email="nobody@x.org", password="x"))
    with app.app_context():
        assert Notification.query.count() == len(ev)


def test_clinician_accounts_get_no_notifications(app):
    c = app.test_client()
    c.post("/register", data=dict(name="Dr Y", email="dr@x.org", password="password1", role="doctor"))
    with app.app_context():
        assert Notification.query.count() == 0
    assert c.get("/my/notifications").status_code == 302  # patient page only


def test_photo_upload_creates_upload_and_measurement_notifications_once(app):
    c, wid = signup(app, "u@x.org")
    upload(c, wid, calibrated=False)
    ev = notes(app, "u@x.org", category="wound")
    assert [e[0] for e in ev][0] == "scan_uploaded"
    meas = [e for e in ev if e[0] in ("measurement_unavailable", "confirmation_required", "measurement_recorded")]
    assert len(meas) == 1 and meas[0][0] != "measurement_recorded"   # no confirmed scale: never "recorded"
    assert meas[0][2] in ("important", "action") and meas[0][5].startswith("/my/scans/")
    # processing the same event again does not duplicate it
    from app import notifications
    with app.test_request_context():
        s = Scan.query.filter_by(parent_id=None).one()
        notifications.scan_uploaded(s)
        notifications.commit_quietly()
    assert len(notes(app, "u@x.org", category="wound")) == len(ev)


def test_calibrated_upload_records_measurement(app):
    c, wid = signup(app, "m@x.org")
    upload(c, wid, calibrated=True)
    titles = [e[1] for e in notes(app, "m@x.org", category="wound")]
    assert "Wound photo uploaded" in titles
    assert "Measurement recorded" in titles or "Manual confirmation required" in titles


def test_treatment_events_and_schedule_update_coalesce(app):
    c, wid = signup(app, "t@x.org")
    c.post("/my/care/treatments", data=dict(name="Silver dressing", category="dressing", wound_id=wid,
                                            start_date=date.today().isoformat()))
    with app.app_context():
        from app.models import Treatment
        tid = Treatment.query.one().id
    for end in (10, 12):  # two schedule edits: one up-to-date notification
        c.post(f"/my/care/treatments/{tid}", data=dict(name="Silver dressing", category="dressing", wound_id=wid,
               start_date=date.today().isoformat(), expected_end=(date.today() + timedelta(days=end)).isoformat()))
    ev = notes(app, "t@x.org", category="treatment")
    assert [e[1] for e in ev] == ["New treatment record saved", "Treatment schedule updated"]
    assert ev[0][5] == f"/my/treatments?tab=treatments#tr-{tid}"
    c.post("/my/care/medications", data=dict(name="Paracetamol", dosage="500 mg", frequency="twice daily",
                                             start_date=date.today().isoformat()))
    assert "Medication record saved" in [e[1] for e in notes(app, "t@x.org", category="treatment")]
    # a failed validation saves nothing and notifies nothing
    n = len(notes(app, "t@x.org"))
    c.post("/my/care/treatments", data=dict(name="", category="dressing"))
    assert len(notes(app, "t@x.org")) == n


def test_journal_submitted_entries_only(app):
    c, wid = signup(app, "j@x.org")
    c.post("/my/journal/save", data=dict(wound_id=wid, entry_date=date.today().isoformat(), observation="Draft text",
                                         action="draft"))
    assert notes(app, "j@x.org", category="journal") == []
    c.post("/my/journal/save", data=dict(wound_id=wid, entry_date=date.today().isoformat(), pain="3",
                                         observation="Less red today", action="submit"))
    ev = notes(app, "j@x.org", category="journal")
    assert [e[1] for e in ev] == ["Daily journal entry saved"] and ev[0][5].startswith("/my/journal/")


def test_report_generated_and_failed(app, monkeypatch):
    c, wid = signup(app, "r@x.org")
    upload(c, wid)
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    ev = notes(app, "r@x.org", category="report")
    assert ev[0][1] == "Medical report ready" and re.match(r"/my/reports/\d+$", ev[0][5])
    import app.portal as portal

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(portal, "create_report", boom)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    ev = notes(app, "r@x.org", category="report")
    assert ev[-1][1] == "Report could not be generated" and ev[-1][2] == "important"


def test_password_change_is_a_security_notification(app):
    c, _ = signup(app, "p@x.org")
    c.post("/my/settings/password", data=dict(current_password="password1", new_password="password2",
                                              confirm_password="password2"))
    ev = [e for e in notes(app, "p@x.org", category="account") if e[0] == "password_changed"]
    assert ev and ev[0][2] == "important"


# --------------------------------------------------------------------------- Care Reminders
def test_due_reminder_is_recorded_once_and_cleared_when_done(app):
    c, wid = signup(app, "c@x.org")
    c.post("/my/care/reminders", data=dict(title="Change dressing", kind="dressing", due_on=date.today().isoformat(),
                                           due_time="00:00", wound_id=wid, notify_present="1", notify="1"))
    c.get("/my/notifications")
    c.get("/my/notifications")
    care = notes(app, "c@x.org", category="care")
    assert len(care) == 1 and care[0][1] == "Time for: Change dressing" and care[0][2] == "important"
    assert care[0][5].startswith("/my/reminders?occ=")
    with app.app_context():
        rid = CareReminder.query.one().id
    c.post(f"/my/care/reminders/{rid}/act", data=dict(action="done", occ=date.today().isoformat()), headers=FETCH)
    c.get("/my/notifications")
    assert notes(app, "c@x.org", category="care")[0][4] is True  # marked read automatically


def test_reminder_notifications_follow_settings(app):
    c, wid = signup(app, "s@x.org")
    c.post("/my/settings/prefs", json={"remind_dressing": False})
    c.post("/my/care/reminders", data=dict(title="Clean wound", kind="cleaning", due_on=date.today().isoformat(),
                                           due_time="00:00", notify_present="1", notify="1"))
    c.get("/my/notifications")
    assert notes(app, "s@x.org", category="care") == []          # that reminder type is switched off
    c.post("/my/settings/prefs", json={"remind_dressing": True, "in_app_alerts": False})
    c.get("/my/notifications")
    assert notes(app, "s@x.org", category="care") == []          # alerts off
    now = datetime.now()
    c.post("/my/settings/prefs", json={"in_app_alerts": True, "quiet_start": (now - timedelta(minutes=5)).strftime("%H:%M"),
                                       "quiet_end": (now + timedelta(minutes=30)).strftime("%H:%M")})
    page = c.get("/my/notifications").get_data(as_text=True)
    if now.strftime("%H:%M") < "23:20" and now.strftime("%H:%M") > "00:10":
        assert notes(app, "s@x.org", category="care") == []      # quiet hours
        assert "active now" in page
    c.post("/my/settings/prefs", json={"quiet_start": None, "quiet_end": None})
    c.get("/my/notifications")
    assert len(notes(app, "s@x.org", category="care")) == 1


# --------------------------------------------------------------------------- actions
def test_read_unread_delete_read_all_and_clear_read(app):
    c, wid = signup(app, "x@x.org")
    upload(c, wid)
    ids = [n for n in (nid(app, "x@x.org", "welcome"), nid(app, "x@x.org", "scan_uploaded"))]
    j = c.post(f"/my/notifications/{ids[0]}/read", headers=FETCH).get_json()
    assert j["ok"] and j["counts"]["read"] == 1
    j = c.post(f"/my/notifications/{ids[0]}/unread", headers=FETCH).get_json()
    assert j["counts"]["read"] == 0
    j = c.post("/my/notifications/read-all", headers=FETCH).get_json()
    assert j["counts"]["unread"] == 0 and j["counts"]["read"] == j["counts"]["total"] >= 3
    r = c.post("/my/notifications/clear-read", headers=FETCH)
    assert r.status_code == 400                                     # confirmation is required
    total = j["counts"]["total"]
    j = c.post(f"/my/notifications/{ids[1]}/delete", headers=FETCH).get_json()
    assert j["counts"]["total"] == total - 1
    j = c.post("/my/notifications/clear-read", data=dict(confirm="yes"), headers=FETCH).get_json()
    assert j["counts"]["total"] == 0
    # a deleted notification is not brought back when the same event is processed again
    from app import notifications
    with app.test_request_context():
        notifications.scan_uploaded(Scan.query.filter_by(parent_id=None).one())
        notifications.commit_quietly()
    assert "scan_uploaded" not in events(app, "x@x.org")
    page = c.get("/my/notifications").get_data(as_text=True)
    assert "No notifications yet" in page
    # without JavaScript the forms redirect back with a message
    upload(c, wid, seed=5, day=2)
    r = c.post(f"/my/notifications/{nid(app, 'x@x.org', 'scan_uploaded')}/read")
    assert r.status_code == 302 and r.headers["Location"].endswith("/my/notifications")


def test_open_marks_read_and_goes_to_the_record_or_explains_it_is_gone(app):
    c, wid = signup(app, "o@x.org")
    upload(c, wid)
    n = nid(app, "o@x.org", "scan_uploaded")
    with app.app_context():
        sid = Scan.query.filter_by(parent_id=None).one().id
    r = c.post(f"/my/notifications/{n}/open")
    assert r.status_code == 302 and r.headers["Location"] == f"/my/scans/{sid}"
    assert notes(app, "o@x.org", event="scan_uploaded")[0][4] is True
    c.post(f"/my/scans/{sid}/delete")
    r = c.post(f"/my/notifications/{n}/open", follow_redirects=True)
    assert "no longer available" in r.get_data(as_text=True)


def test_patient_isolation(app):
    a, wid = signup(app, "one@x.org")
    upload(a, wid)
    b, _ = signup(app, "two@x.org", name="Other Person")
    mine = nid(app, "one@x.org", "scan_uploaded")
    for path in (f"/my/notifications/{mine}/read", f"/my/notifications/{mine}/unread", f"/my/notifications/{mine}/delete",
                 f"/my/notifications/{mine}/open"):
        assert b.post(path, headers=FETCH).status_code == 404, path
    b.post("/my/notifications/read-all", headers=FETCH)
    b.post("/my/notifications/clear-read", data=dict(confirm="yes"), headers=FETCH)
    assert notes(app, "one@x.org", event="scan_uploaded")[0][4] is False  # untouched by the other patient
    page = b.get("/my/notifications").get_data(as_text=True)
    assert "Wound photo uploaded" not in page and "Left heel" not in page.split('id="ncList"')[1]
    assert b.get("/my/notifications/api/summary").get_json()["total"] == len(notes(app, "two@x.org"))


# --------------------------------------------------------------------------- page, badge, themes
def test_page_summary_filters_badge_and_themes(app):
    c, wid = signup(app, "v@x.org")
    upload(c, wid, calibrated=False)
    html = c.get("/my/notifications").get_data(as_text=True)
    for s in ("Total notifications", "Unread", "Important", 'data-filter="cat:care"', 'data-filter="cat:account"',
              'id="ncSearch"', 'id="ncDate"', "Mark all as read", "Clear read", "Clear read notifications?",
              "No e-mail, SMS or phone push messages are sent", "Wound photo uploaded", "Today", "Action required"
              if "confirmation_required" in events(app, "v@x.org") else "Important"):
        assert s in html, s
    assert "Coming soon" not in html
    unread = c.get("/my/notifications/api/summary").get_json()["unread"]
    assert unread >= 3
    home = c.get("/my/").get_data(as_text=True)
    assert f'data-notif-badge aria-label="{unread} unread">{unread}</b>' in home
    c.post("/my/settings/prefs", json={"theme": "dark", "comfort": True})
    html = c.get("/my/notifications").get_data(as_text=True)
    assert 'data-theme="dark"' in html and "comfort" in html and "notifications.css" in html
    # sidebar order and active item
    acct = html.split(">Account</p>", 1)[1].split("</nav>", 1)[0]
    assert re.findall(r"<span>([^<]+)</span>", acct) == ["Settings", "Notifications", "Help &amp; Support", "Sign Out"]
    assert re.findall(r'class="on" aria-current=page>\s*<svg.*?</svg><span>([^<]+)</span>', html, re.S) == ["Notifications"]


def test_static_assets_exist_and_reuse_existing_alerts():
    root = os.path.dirname(os.path.dirname(__file__))
    js = open(os.path.join(root, "app", "static", "js", "notifications.js"), encoding="utf-8").read()
    alerts = open(os.path.join(root, "app", "static", "js", "care-alerts.js"), encoding="utf-8").read()
    assert "WoundScanAlerts" in js and "data-notif-badge" in alerts and "new Notification(" in alerts
    assert os.path.exists(os.path.join(root, "app", "static", "css", "notifications.css"))
