"""Settings: appearance/comfort preferences (persisted per account, rendered before first paint), validation,
in-app reminder alerts that follow the alert settings (Care Reminders, no second engine), privacy choices that
really gate the assistant and reports, data export limited to the signed-in patient, password change and the
account deletion request."""
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta

import pytest

from app import create_app, db
from app.models import CareReminder, MedicalReport, UserPreference
from app.settings import alert_reminders, in_quiet_hours
from tests.test_chat import Recorder, ask, env, patient  # noqa: F401  (env is a fixture)

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)


def signup(app, email, location="Left heel"):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat Example", email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def prefs(c, **patch):
    return c.post("/my/settings/prefs", data=json.dumps(patch), content_type="application/json")


def html_tag(c, path="/my/"):
    return re.search(r"<html[^>]*>", c.get(path).get_data(as_text=True)).group(0)


# --------------------------------------------------------------------------- page and theme
def test_settings_page_replaces_coming_soon_and_has_every_section(app):
    c, _ = signup(app, "s1@x.org")
    page = c.get("/my/settings").get_data(as_text=True)
    assert "Coming soon" not in page
    for sec in ("account", "appearance", "personal", "notifications", "accessibility", "privacy", "data", "about"):
        assert f'id="{sec}"' in page and f'data-tab="{sec}"' in page
    for theme in ("light", "dark", "system"):
        assert f'name="theme" value="{theme}"' in page
    assert "Smart Comfort Mode" in page and "Privacy Control Centre" in page
    # only translated interface languages can be chosen
    assert re.search(r'value="ta"[^>]*data-pref-radio="ui_lang"[^>]*disabled', page)
    assert "Not translated yet" in page


def test_theme_and_comfort_persist_and_render_before_paint(app):
    c, _ = signup(app, "s2@x.org")
    assert 'data-theme-pref="light"' in html_tag(c)                     # default keeps the existing look
    r = prefs(c, theme="dark", comfort=True, text_size="xl", density="compact", high_contrast=True, reduce_motion=True)
    assert r.status_code == 200 and r.get_json()["ui"]["classes"] == "comfort hc reduce-motion"
    for path in ("/my/", "/my/journal", "/my/treatments", "/my/reports", "/my/reminders", "/my/timeline", "/my/settings"):
        tag = html_tag(c, path)
        assert 'data-theme-pref="dark"' in tag and 'data-theme="dark"' in tag and 'data-text="xl"' in tag, path
        assert 'data-density="compact"' in tag and "comfort" in tag and "hc" in tag, path
    page = c.get("/my/").get_data(as_text=True)
    # the inline bootstrap runs before the stylesheet (no flash of the wrong theme)
    assert page.index('prefers-color-scheme: dark') < page.index("css/style.css")
    # system default is resolved in the browser
    prefs(c, theme="system")
    tag = html_tag(c)
    assert 'data-theme-pref="system"' in tag and 'data-theme="light"' in tag   # server default; script resolves


def test_preferences_survive_logout_and_login(app):
    c, _ = signup(app, "s3@x.org")
    prefs(c, theme="dark", comfort=True)
    c.post("/logout")
    assert c.get("/my/").status_code == 302
    c.post("/login", data=dict(email="s3@x.org", password="password1"))
    tag = html_tag(c)
    assert 'data-theme-pref="dark"' in tag and "comfort" in tag


def test_preferences_are_per_account(app):
    a, _ = signup(app, "pa@x.org")
    b, _ = signup(app, "pb@x.org")
    prefs(a, theme="dark", comfort=True, chat_lang="ta")
    assert 'data-theme-pref="light"' in html_tag(b) and "comfort" not in html_tag(b)
    assert b.get("/my/chat/api/state").get_json()["language"] == "auto"
    assert a.get("/my/chat/api/state").get_json()["language"] == "ta"     # same store the chatbot uses
    with app.app_context():
        assert UserPreference.query.count() == 1


def test_preference_validation(app):
    c, _ = signup(app, "s4@x.org")
    for bad in ({"theme": "purple"}, {"text_size": "huge"}, {"ui_lang": "ta"}, {"reminder_time": "25:00"},
                {"quiet_start": "7pm"}, {"comfort": "yes"}, {"user_id": 99}, {"deletion_requested_at": "2020-01-01"},
                {"chat_lang": "fr"}):
        r = prefs(c, **bad)
        assert r.status_code == 400 and r.get_json()["error"], bad
    assert prefs(c).status_code == 400
    assert c.post("/my/settings/prefs", data="not json", content_type="application/json").status_code == 400
    # a rejected batch saves nothing
    prefs(c, theme="dark", text_size="huge")
    assert 'data-theme-pref="light"' in html_tag(c)


def test_settings_need_sign_in(app):
    c = app.test_client()
    assert c.get("/my/settings").status_code == 302
    assert c.post("/my/settings/prefs", json={"theme": "dark"}).status_code in (302, 401)
    assert c.get("/my/settings/export.json").status_code in (302, 401)


def test_theme_changes_do_not_touch_medical_data(app):
    c, wid = signup(app, "s5@x.org")
    c.post("/my/care/reminders", data=dict(title="Dressing change", kind="dressing", due_on=D(0)))
    with app.app_context():
        before = (CareReminder.query.one().due_on, db.session.execute(db.text("select count(*) from wounds")).scalar())
    prefs(c, theme="dark", comfort=True, text_size="xxl", density="comfortable", high_contrast=True)
    with app.app_context():
        after = (CareReminder.query.one().due_on, db.session.execute(db.text("select count(*) from wounds")).scalar())
    assert before == after


# --------------------------------------------------------------------------- reminder alerts
def test_in_app_alert_follows_settings(app):
    c, wid = signup(app, "al@x.org")
    c.post("/my/care/reminders", data=dict(title="Change dressing", kind="dressing", due_on=D(1)))
    assert "Change dressing" in c.get("/my/").get_data(as_text=True) and "rem-alert" in c.get("/my/").get_data(as_text=True)
    assert "rem-alert" not in c.get("/my/reminders").get_data(as_text=True)   # not repeated on its own page
    prefs(c, remind_dressing=False)
    assert "rem-alert" not in c.get("/my/").get_data(as_text=True)
    prefs(c, remind_dressing=True, in_app_alerts=False)
    assert "rem-alert" not in c.get("/my/").get_data(as_text=True)
    prefs(c, in_app_alerts=True)
    c.post("/my/settings/alerts/snooze", data={"for": "1h"})
    assert "rem-alert" not in c.get("/my/").get_data(as_text=True)
    c.post("/my/settings/alerts/snooze", data={"for": "clear"})
    assert "rem-alert" in c.get("/my/").get_data(as_text=True)
    # snoozing one reminder hides its alert but keeps its due date
    with app.app_context():
        rid, due = CareReminder.query.one().id, CareReminder.query.one().due_on
    assert c.post(f"/my/care/reminders/{rid}/snooze", data={"for": "tomorrow"}).status_code == 302
    assert "rem-alert" not in c.get("/my/").get_data(as_text=True)
    assert "Alert snoozed until" in c.get("/my/reminders").get_data(as_text=True)
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        assert r.due_on == due and r.snoozed_until > datetime.now()
    c.post(f"/my/care/reminders/{rid}/snooze", data={"for": "clear"})
    assert "rem-alert" in c.get("/my/").get_data(as_text=True)


def test_alert_timing_and_quiet_hours():
    p = UserPreference(user_id=1, in_app_alerts=True, remind_dressing=True, remind_medication=True, remind_appointment=True,
                       remind_review=True, remind_other=True, reminder_time="09:00", quiet_start="22:00", quiet_end="07:00")
    assert in_quiet_hours(p, datetime(2026, 1, 1, 23, 30)) and in_quiet_hours(p, datetime(2026, 1, 1, 6, 59))
    assert not in_quiet_hours(p, datetime(2026, 1, 1, 7, 0)) and not in_quiet_hours(p, datetime(2026, 1, 1, 21, 59))
    p.quiet_start, p.quiet_end = "13:00", "14:00"
    assert in_quiet_hours(p, datetime(2026, 1, 1, 13, 30)) and not in_quiet_hours(p, datetime(2026, 1, 1, 14, 0))
    p.quiet_end = None
    assert not in_quiet_hours(p, datetime(2026, 1, 1, 13, 30))                 # half-set quiet hours do nothing


def test_untimed_reminder_alerts_from_preferred_time(app):
    c, _ = signup(app, "tm@x.org")
    c.post("/my/care/reminders", data=dict(title="Take tablet", kind="medication", due_on=D(0)))
    c.post("/my/care/reminders", data=dict(title="Clinic", kind="appointment", due_on=D(0), due_time="15:00"))
    with app.app_context():
        from app.models import Patient
        pat = Patient.query.one()
        p = UserPreference(user_id=pat.doctor_id, in_app_alerts=True, remind_dressing=True, remind_medication=True,
                           remind_appointment=True, remind_review=True, remind_other=True, reminder_time="09:00")
        today = datetime.combine(TODAY, datetime.min.time())
        assert [r.title for r in alert_reminders(pat, p, today.replace(hour=8))] == []
        assert [r.title for r in alert_reminders(pat, p, today.replace(hour=10))] == ["Take tablet"]
        assert [r.title for r in alert_reminders(pat, p, today.replace(hour=16))] == ["Take tablet", "Clinic"]


def test_reminder_time_prefills_forms_and_snooze_is_owner_only(app):
    a, _ = signup(app, "ra@x.org")
    b, _ = signup(app, "rb@x.org")
    prefs(a, reminder_time="08:15")
    assert 'name="due_time" value="08:15"' in a.get("/my/reminders").get_data(as_text=True)
    a.post("/my/care/reminders", data=dict(title="A's reminder", kind="other", due_on=D(0)))
    with app.app_context():
        rid = CareReminder.query.one().id
    assert b.post(f"/my/care/reminders/{rid}/snooze", data={"for": "1h"}).status_code == 404


# --------------------------------------------------------------------------- privacy choices
def test_assistant_record_sharing_switch(env):
    app, rec = env
    c, wid = patient(app)
    ask(c, "How is my wound?")
    assert rec.context.get("records_shared") is not False and "wounds" in json.dumps(rec.context)
    prefs(c, share_ai_records=False)
    ask(c, "How is my wound?")
    ctx = rec.context
    assert ctx["records_shared"] is False and "Left heel" not in json.dumps(ctx)
    assert "general wound-care questions only" in ctx["note"]
    prefs(c, share_ai_records=True)
    ask(c, "How is my wound?")
    assert "Left heel" in json.dumps(rec.context)


def test_journal_in_reports_switch(app):
    c, wid = signup(app, "jr@x.org")
    c.post("/my/journal/save", data=dict(wound_id=wid, entry_date=D(1), observation="PRIVATE NOTE", pain="3", action="submit"))
    prefs(c, share_journal_reports=False)
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        snap = MedicalReport.query.one().data
    assert snap["journal"]["withheld"] is True and "PRIVATE NOTE" not in json.dumps(snap)
    pdf = c.get(r.headers["Location"].rstrip("/") + "/pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    prefs(c, share_journal_reports=True)
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        latest = MedicalReport.query.order_by(MedicalReport.id.desc()).first().data
    assert "PRIVATE NOTE" in json.dumps(latest)


def test_data_export_contains_only_own_records(app):
    a, wa = signup(app, "ea@x.org", "Left heel")
    b, wb = signup(app, "eb@x.org", "Right hand")
    a.post("/my/journal/save", data=dict(wound_id=wa, entry_date=D(0), observation="ALICE NOTE", action="submit"))
    b.post("/my/journal/save", data=dict(wound_id=wb, entry_date=D(0), observation="BOB NOTE", action="submit"))
    r = a.get("/my/settings/export.json")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"] and r.headers["Cache-Control"] == "no-store"
    body = r.get_data(as_text=True)
    data = json.loads(body)
    assert data["account"]["email"] == "ea@x.org" and "ALICE NOTE" in body
    assert "BOB NOTE" not in body and "eb@x.org" not in body and "Right hand" not in body
    assert "password_hash" not in body and "image_path" not in body
    assert {w["location"] for w in data["wounds"]} == {"Left heel"}


def test_privacy_counts_are_real(app):
    c, wid = signup(app, "pc@x.org")
    page = c.get("/my/settings").get_data(as_text=True)
    assert re.search(r"<b>1</b><small>Wounds</small>", page) and re.search(r"<b>0</b><small>Wound photos</small>", page)
    assert "encrypt" not in page.lower()                       # no security claims the app can't back up


# --------------------------------------------------------------------------- account
def test_change_password(app):
    c, _ = signup(app, "pw@x.org")
    c.post("/my/settings/password", data=dict(current_password="nope", new_password="newpass12", confirm_password="newpass12"))
    c.post("/my/settings/password", data=dict(current_password="password1", new_password="short", confirm_password="short"))
    c.post("/my/settings/password", data=dict(current_password="password1", new_password="newpass12", confirm_password="other123"))
    c.post("/logout")
    assert c.post("/login", data=dict(email="pw@x.org", password="password1")).headers["Location"] != "/login"
    c.post("/my/settings/password", data=dict(current_password="password1", new_password="newpass12", confirm_password="newpass12"))
    c.post("/logout")
    c.post("/login", data=dict(email="pw@x.org", password="password1"))
    assert c.get("/my/").status_code == 302                    # old password no longer works
    c.post("/login", data=dict(email="pw@x.org", password="newpass12"))
    assert c.get("/my/").status_code == 200


def test_account_deletion_is_a_request_that_deletes_nothing(app):
    c, wid = signup(app, "del@x.org")
    c.post("/my/settings/deletion", data=dict(confirm="yes"))
    with app.app_context():
        assert UserPreference.query.filter(UserPreference.deletion_requested_at.isnot(None)).count() == 0
    c.post("/my/settings/deletion", data=dict(confirm="DELETE"))
    page = c.get("/my/settings").get_data(as_text=True)
    assert "nothing has been deleted yet" in page and "Withdraw my request" in page
    assert c.get(f"/my/wounds/{wid}").status_code == 200        # records untouched
    c.post("/my/settings/deletion", data=dict(action="cancel"))
    assert "Withdraw my request" not in c.get("/my/settings").get_data(as_text=True)


def test_voice_language_preference_preselects_journal_language(app):
    c, wid = signup(app, "vl@x.org")
    prefs(c, voice_lang="te")
    assert '<option value="te" selected' in c.get(f"/my/journal/new?wound={wid}").get_data(as_text=True)
