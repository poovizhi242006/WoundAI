"""Care Reminders panel: repeating schedules, snooze, reschedule (no duplicates, original kept), done / cancel / pause,
history, missed-care recovery wording, consistency figures, conflicts, alerts, timezone, isolation and persistence."""
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta

import pytest

from app import create_app, db
from app.models import CareReminder, Patient, ReminderEvent, ReminderOccurrence, UserPreference
from app.reminders import (alert_occurrences, consistency, needs_attention, now_for, occurrences, panel, series_dates)

TODAY = date.today()
iso = lambda n: (TODAY + timedelta(days=n)).isoformat()  # n days from today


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


def add(c, **kw):
    data = dict(title="Change dressing", kind="dressing", due_on=iso(0), notify_present="1", notify="1")
    data.update(kw)
    return c.post("/my/care/reminders", data=data)


def rid_of(app, title):
    with app.app_context():
        return CareReminder.query.filter_by(title=title).order_by(CareReminder.id.desc()).first().id


def act(c, rid, **kw):
    return c.post(f"/my/care/reminders/{rid}/act", data=kw, headers={"X-Requested-With": "fetch"})


def backdate(app, rid, days):
    """Pretend the reminder was created `days` ago (so earlier occurrences exist)."""
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        r.created_at = datetime.now() - timedelta(days=days)
        db.session.commit()


# --------------------------------------------------------------------------- page
def test_panel_renders_empty_and_with_reminders_in_both_themes(app):
    c, wid = signup(app, "e@x.org")
    html = c.get("/my/reminders").get_data(as_text=True)
    for s in ("Care Reminders", "Next care activity", "Start your care schedule", "Today's scheduled", "Calendar",
              "Consistency", "Care journey", "No reminders yet", "never sets doses"):
        assert s in html, s
    add(c, title="Morning tablet", kind="medication", due_time="23:59", repeat="daily", wound_id=wid, source="care_team")
    c.post("/my/settings/prefs", json={"theme": "dark"})
    html = c.get("/my/reminders").get_data(as_text=True)
    assert 'data-theme="dark"' in html and "Morning tablet" in html and "Every day" in html
    assert "From my care team&#39;s instructions · patient-entered" in html or "From my care team's instructions · patient-entered" in html
    assert "rem-alert" not in html


# --------------------------------------------------------------------------- create / edit / recurrence
def test_create_with_full_fields_and_history(app):
    c, wid = signup(app, "c@x.org")
    r = add(c, title="Clean wound", kind="cleaning", description="Saline, pat dry", due_on=iso(1), due_time="08:30",
            repeat="weekly", repeat_days=["0", "3"], end_on=iso(60), notes="Use gloves", wound_id=wid, source="care_team", notify="0")
    assert r.status_code == 302
    with app.app_context():
        rem = CareReminder.query.one()
        assert (rem.kind, rem.repeat, rem.weekdays, rem.due_time, rem.source, rem.notify, rem.wound_id) == \
               ("cleaning", "weekly", [0, 3], "08:30", "care_team", False, wid)
        assert rem.description == "Saline, pat dry" and rem.end_on == TODAY + timedelta(days=60)
        assert [e.action for e in rem.events] == ["created"]
        days = series_dates(rem, TODAY, TODAY + timedelta(days=27))
        assert days and all(d.weekday() in (0, 3) for d in days) and all(d >= TODAY + timedelta(days=1) for d in days)
    # invalid inputs are refused and nothing is saved
    for bad in (dict(title=""), dict(due_on="nope"), dict(due_time="25:61"), dict(repeat="daily", end_on=iso(-3)),
                dict(repeat="interval", repeat_every="0")):
        add(c, **bad)
    with app.app_context():
        assert CareReminder.query.count() == 1


def test_recurrence_rules(app):
    with app.app_context():
        mk = lambda **kw: CareReminder(patient_id=1, title="x", kind="other", created_at=datetime(2026, 1, 1), status="active", **kw)
        d = series_dates(mk(due_on=date(2026, 1, 1), repeat="interval", repeat_every=3), date(2026, 1, 1), date(2026, 1, 10))
        assert d == [date(2026, 1, 1), date(2026, 1, 4), date(2026, 1, 7), date(2026, 1, 10)]
        m = series_dates(mk(due_on=date(2026, 1, 31), repeat="monthly"), date(2026, 1, 1), date(2026, 4, 30))
        assert m == [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)]
        e = series_dates(mk(due_on=date(2026, 1, 1), repeat="daily", end_on=date(2026, 1, 3)), date(2026, 1, 1), date(2026, 1, 9))
        assert e == [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]
        late = mk(due_on=date(2026, 1, 1), repeat="daily")
        late.created_at = datetime(2026, 1, 5)
        assert series_dates(late, date(2026, 1, 1), date(2026, 1, 6)) == [date(2026, 1, 5), date(2026, 1, 6)]  # nothing before creation


def test_edit_one_off_keeps_original_and_logs(app):
    c, _ = signup(app, "ed@x.org")
    add(c, title="Clinic", kind="appointment", due_on=iso(3), due_time="10:00")
    rid = rid_of(app, "Clinic")
    c.post(f"/my/care/reminders/{rid}/edit", data=dict(title="Clinic visit", kind="followup", due_on=iso(4), due_time="11:00",
                                                         repeat="none", notify_present="1", notify="1"))
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        assert (r.title, r.kind, r.due_on, r.due_time) == ("Clinic visit", "followup", TODAY + timedelta(days=4), "11:00")
        assert (r.original_due_on, r.original_due_time) == (TODAY + timedelta(days=3), "10:00")
        assert CareReminder.query.count() == 1 and r.events[-1].action == "edited" and "Schedule" in r.events[-1].detail


def test_changing_a_started_series_keeps_history(app):
    c, _ = signup(app, "sp@x.org")
    add(c, title="Tablet", kind="medication", due_on=iso(-5), due_time="08:00", repeat="daily")
    rid = rid_of(app, "Tablet")
    backdate(app, rid, 6)
    assert act(c, rid, action="done", occ=iso(-2)).status_code == 200
    c.post(f"/my/care/reminders/{rid}/edit", data=dict(title="Tablet", kind="medication", due_on=iso(-5), due_time="09:00",
                                                         repeat="daily", notify_present="1", notify="1"))
    with app.app_context():
        old, new = CareReminder.query.order_by(CareReminder.id).all()
        assert old.end_on == TODAY - timedelta(days=1) and old.due_time == "08:00"
        assert new.parent_id == old.id and new.due_on == TODAY and new.due_time == "09:00"
        assert ReminderOccurrence.query.filter_by(reminder_id=old.id, occ_date=TODAY - timedelta(days=2)).one().done_at
        pat = Patient.query.one()
        occs = occurrences(pat, TODAY - timedelta(days=5), TODAY + timedelta(days=2))
        assert [o.time for o in occs if o.on < TODAY] == ["08:00"] * 5 and {o.time for o in occs if o.on >= TODAY} == {"09:00"}


# --------------------------------------------------------------------------- done / snooze / reschedule / cancel
def test_done_snooze_reschedule_one_off_without_duplicates(app):
    c, _ = signup(app, "o@x.org")
    add(c, title="Photo check-in", kind="photo", due_on=iso(0), due_time="00:00")
    rid = rid_of(app, "Photo check-in")
    occ = iso(0)
    for m in (15, 30, 60):
        assert act(c, rid, action="snooze", occ=occ, minutes=str(m)).status_code == 200
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        assert r.snoozed_until > datetime.now() + timedelta(minutes=55) and r.due_on == TODAY  # schedule unchanged
    assert act(c, rid, action="snooze", occ=occ, until=(datetime.now() - timedelta(hours=1)).isoformat(timespec="minutes")).status_code == 400
    assert act(c, rid, action="snooze", occ=occ, until=(datetime.now() + timedelta(days=9)).isoformat(timespec="minutes")).status_code == 400
    assert act(c, rid, action="snooze", occ=occ, until=(datetime.now() + timedelta(hours=3)).isoformat(timespec="minutes")).status_code == 200
    assert act(c, rid, action="reschedule", occ=occ, on=iso(-1), time="09:00").status_code == 400   # not in the past
    assert act(c, rid, action="reschedule", occ=occ, on=iso(2), time="18:45").status_code == 200
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        assert CareReminder.query.count() == 1
        assert (r.due_on, r.due_time, r.original_due_on, r.original_due_time, r.snoozed_until) == (TODAY + timedelta(days=2), "18:45", TODAY, "00:00", None)
        ev = ReminderEvent.query.filter_by(action="rescheduled").one()
        assert ev.from_at == f"{TODAY.isoformat()}T00:00" and ev.to_at == f"{iso(2)}T18:45"
    assert act(c, rid, action="done", occ=iso(0)).status_code == 200   # the occurrence is keyed by its original date
    assert act(c, rid, action="undone", occ=iso(0)).status_code == 200
    assert act(c, rid, action="skip", occ=iso(0)).status_code == 200   # one-off: cancels the reminder
    with app.app_context():
        r = db.session.get(CareReminder, rid)
        assert r.status == "cancelled" and r.done_at is None
    assert act(c, rid, action="done", occ=iso(0)).status_code == 400   # cancelled: restore first
    assert act(c, rid, action="restore").status_code == 200
    h = c.get(f"/my/care/reminders/{rid}/history").get_json()
    acts = [e["label"] for e in h["events"]]
    assert acts[0] == "Restored" and "Rescheduled" in acts and "Snoozed" in acts and "Created" in acts


def test_recurring_occurrence_actions_affect_one_occurrence_only(app):
    c, _ = signup(app, "rc@x.org")
    add(c, title="Dressing", kind="dressing", due_on=iso(0), due_time="23:58", repeat="daily")
    rid = rid_of(app, "Dressing")
    assert act(c, rid, action="done", occ=iso(1)).status_code == 200
    assert act(c, rid, action="reschedule", occ=iso(2), on=iso(3), time="07:00").status_code == 200
    assert act(c, rid, action="skip", occ=iso(4)).status_code == 200
    assert act(c, rid, action="done", occ="2001-01-01").status_code == 404     # not on the schedule
    with app.app_context():
        pat = Patient.query.one()
        occs = {o.key: o for o in occurrences(pat, TODAY, TODAY + timedelta(days=5))}
        now = datetime.now()
        assert occs[TODAY + timedelta(days=1)].state(now) == "done"
        moved = occs[TODAY + timedelta(days=2)]
        assert moved.moved and moved.on == TODAY + timedelta(days=3) and moved.time == "07:00" and moved.orig_time == "23:58"
        assert occs[TODAY + timedelta(days=3)].time == "23:58"  # the series' own day-3 activity is still there
        assert occs[TODAY + timedelta(days=4)].state(now) == "cancelled" and occs[TODAY + timedelta(days=5)].state(now) == "upcoming"
        assert CareReminder.query.count() == 1 and ReminderOccurrence.query.count() == 3


def test_pause_resume_and_cancel_series(app):
    c, _ = signup(app, "pr@x.org")
    add(c, title="Journal", kind="journal", due_on=iso(0), repeat="daily")
    rid = rid_of(app, "Journal")
    assert act(c, rid, action="resume").status_code == 400
    assert act(c, rid, action="pause").status_code == 200
    with app.app_context():
        pat = Patient.query.one()
        assert occurrences(pat, TODAY, TODAY + timedelta(days=5)) == []
        r = db.session.get(CareReminder, rid)
        r.paused_on = TODAY  # resume on a later day: the paused gap stays empty
        db.session.commit()
    assert act(c, rid, action="resume").status_code == 200
    with app.app_context():
        assert len(occurrences(Patient.query.one(), TODAY, TODAY + timedelta(days=5))) == 6
    assert act(c, rid, action="cancel").status_code == 200
    with app.app_context():
        assert occurrences(Patient.query.one(), TODAY, TODAY + timedelta(days=5)) == []
        assert db.session.get(CareReminder, rid) is not None  # history kept
    c.post(f"/my/care/reminders/{rid}/delete")
    with app.app_context():
        assert CareReminder.query.count() == 0 and ReminderEvent.query.count() == 0


# --------------------------------------------------------------------------- recovery, consistency, insights
def test_recovery_and_consistency_use_only_recorded_confirmations(app):
    c, wid = signup(app, "cs@x.org")
    add(c, title="Tablet", kind="medication", due_on=iso(-10), due_time="08:00", repeat="daily", wound_id=wid)
    add(c, title="Old visit", kind="appointment", due_on=iso(-20), due_time="10:00")
    rid = rid_of(app, "Tablet")
    backdate(app, rid, 11)
    for n in (-1, -2, -3):
        act(c, rid, action="done", occ=iso(n))
    act(c, rid, action="skip", occ=iso(-4))
    with app.app_context():
        pat = Patient.query.one()
        now = datetime.combine(TODAY, datetime.min.time()).replace(hour=7)   # before today's 08:00
        occs = occurrences(pat, TODAY - timedelta(days=90), TODAY + timedelta(days=60))
        cst = consistency(occs, now)
        # last 7 days: 6 due (day -4 cancelled, today not yet due), 3 done
        assert cst["week"] == {"done": 3, "total": 5, "awaiting": 2, "snoozed": 0, "rate": 60}
        att = needs_attention(occs, now)
        titles = [(o.title, o.on) for o in att]
        assert ("Old visit", TODAY - timedelta(days=20)) in titles                       # one-off: kept until confirmed
        assert all(o.on >= TODAY - timedelta(days=7) for o in att if o.r.repeats)        # repeating: last 7 days only
        assert not any(o.state(now) == "done" for o in att)
        data = panel(pat, now)
        assert data["stats"]["today"] == 1 and data["stats"]["today_done"] == 0 and data["stale"] >= 1
        assert any(t == "Most often completed" for _, t, _ in data["insights"])
        assert "missed" not in json.dumps([i[2] for i in data["insights"]]).lower()
    html = c.get("/my/reminders").get_data(as_text=True)
    assert "Schedule needs attention" in html and "awaiting confirmation" in html.lower() and "Date passed" in html
    assert "missed" not in re.sub(r"<[^>]+>", " ", html).lower().replace("does not mean it was missed", "")


# --------------------------------------------------------------------------- conflicts, calendar API
def test_conflict_check_warns_without_changing_anything(app):
    c, _ = signup(app, "cf@x.org")
    add(c, title="Tablet", kind="medication", due_on=iso(1), due_time="09:00", repeat="daily")
    form = dict(title="Clinic", kind="appointment", due_on=iso(2), due_time="09:10", repeat="none")
    j = c.post("/my/care/reminders/check", data=form).get_json()
    assert [x["title"] for x in j["conflicts"]] == ["Tablet"] and j["conflicts"][0]["date"] == iso(2)
    assert c.post("/my/care/reminders/check", data=dict(form, due_time="09:30")).get_json()["conflicts"] == []
    rid = rid_of(app, "Tablet")
    assert c.post("/my/care/reminders/check", data=dict(form, title="Tablet", due_time="09:00", rid=str(rid))).get_json()["conflicts"] == []
    with app.app_context():
        assert CareReminder.query.count() == 1 and ReminderEvent.query.count() == 1
        pat = Patient.query.one()
    add(c, **form)
    with app.app_context():
        data = panel(Patient.query.one(), datetime.now())
        assert any({o.title for o in cl["items"]} == {"Tablet", "Clinic"} for cl in data["conflicts"])


def test_occurrence_api_ranges(app):
    c, _ = signup(app, "api@x.org")
    add(c, title="Weekly", kind="general", due_on=iso(0), repeat="weekly", repeat_days=[str(TODAY.weekday())])
    j = c.get(f"/my/care/reminders/api/occurrences?start={iso(0)}&end={iso(120)}").get_json()
    assert len(j["occs"]) == 18 and all(o["title"] == "Weekly" for o in j["occs"])
    assert c.get(f"/my/care/reminders/api/occurrences?start={iso(0)}&end={iso(400)}").status_code == 400


# --------------------------------------------------------------------------- multi-wound, isolation, persistence
def test_patient_isolation(app):
    a, wa = signup(app, "a@x.org")
    add(a, title="Alice tablet", kind="medication", due_on=iso(0), repeat="daily", wound_id=wa)
    rid = rid_of(app, "Alice tablet")
    b, wb = signup(app, "b@x.org", "Elbow")
    assert add(b, title="Sneaky", wound_id=wa).status_code == 404                    # someone else's wound
    for url, data in ((f"/my/care/reminders/{rid}/act", dict(action="done", occ=iso(0))),
                      (f"/my/care/reminders/{rid}/act", dict(action="pause")),
                      (f"/my/care/reminders/{rid}/edit", dict(title="x", due_on=iso(0))),
                      (f"/my/care/reminders/{rid}/delete", {})):
        assert b.post(url, data=data).status_code == 404
    assert b.get(f"/my/care/reminders/{rid}/history").status_code == 404
    assert b.get(f"/my/care/reminders/api/occurrences?start={iso(0)}&end={iso(5)}").get_json()["occs"] == []
    assert "Alice" not in b.get("/my/reminders").get_data(as_text=True)
    assert b.post("/my/care/reminders/check", data=dict(title="x", due_on=iso(0), due_time="09:00", repeat="daily")).get_json()["conflicts"] == []
    with app.app_context():
        assert ReminderOccurrence.query.count() == 0 and CareReminder.query.count() == 1


def test_wounds_filtered_and_persistence_across_restart(app):
    c, w1 = signup(app, "mw@x.org")
    r = c.post("/my/profile", data=dict(action="wound", location="Elbow", etiology=""))
    w2 = int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))
    add(c, title="Heel dressing", wound_id=w1, repeat="daily")
    add(c, title="Elbow dressing", wound_id=w2, due_time="23:59")
    occs = c.get(f"/my/care/reminders/api/occurrences?start={iso(0)}&end={iso(0)}").get_json()["occs"]
    assert {(o["title"], o["wound_id"]) for o in occs} == {("Heel dressing", w1), ("Elbow dressing", w2)}
    rid = rid_of(app, "Heel dressing")
    act(c, rid, action="done", occ=iso(0))
    app2 = create_app(SQLALCHEMY_DATABASE_URI=app.config["SQLALCHEMY_DATABASE_URI"], UPLOAD_FOLDER=app.config["UPLOAD_FOLDER"],
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", REPORT_PDF_CORE_FONTS=True)
    with app2.app_context():
        assert CareReminder.query.count() == 2 and ReminderOccurrence.query.one().done_at is not None


# --------------------------------------------------------------------------- alerts, timezone, chatbot
def test_alerts_follow_settings_per_reminder_switch_and_pause(app):
    c, _ = signup(app, "al@x.org")
    add(c, title="Quiet one", kind="general", due_on=iso(-1), notify="0")
    add(c, title="Loud one", kind="general", due_on=iso(-1))
    add(c, title="Daily", kind="medication", due_on=iso(0), due_time="00:00", repeat="daily")
    with app.app_context():
        pat = Patient.query.one()
        p = UserPreference(user_id=pat.doctor_id, in_app_alerts=True, remind_dressing=True, remind_medication=True,
                           remind_appointment=True, remind_review=True, remind_other=True)
        noon = datetime.combine(TODAY, datetime.min.time()).replace(hour=12)
        assert sorted(o.title for o in alert_occurrences(pat, p, noon)) == ["Daily", "Loud one"]
        p.remind_medication = False
        assert [o.title for o in alert_occurrences(pat, p, noon)] == ["Loud one"]
        p.quiet_start, p.quiet_end = "11:00", "13:00"
        assert alert_occurrences(pat, p, noon) == []
    rid = rid_of(app, "Daily")
    act(c, rid, action="pause")
    j = c.get("/my/care/reminders/api/alerts").get_json()
    assert [a["title"] for a in j["alerts"]] == ["Loud one"] and j["enabled"] is False
    c.post("/my/settings/prefs", json={"browser_alerts": True})
    assert c.get("/my/care/reminders/api/alerts").get_json()["enabled"] is True


def test_timezone_preference(app):
    c, _ = signup(app, "tz@x.org")
    assert c.post("/my/settings/prefs", json={"timezone": "Mars/Olympus"}).status_code == 400
    assert c.post("/my/settings/prefs", json={"timezone": "Pacific/Kiritimati"}).status_code == 200
    with app.app_context():
        pat = Patient.query.one()
        from zoneinfo import ZoneInfo
        expect = datetime.now(ZoneInfo("Pacific/Kiritimati")).replace(tzinfo=None)
        assert abs((now_for(pat) - expect).total_seconds()) < 5


def test_chatbot_sees_scheduled_reminders(app):
    from app.chat import patient_context, topics_for

    c, _ = signup(app, "ch@x.org")
    add(c, title="Evening tablet", kind="medication", due_on=iso(1), due_time="20:00", repeat="daily", source="care_team")
    assert "reminder" in topics_for("What is scheduled tomorrow?")
    with app.app_context():
        ctx = patient_context(Patient.query.one(), {"reminder"})
        cr = ctx["care_reminders"]
        assert cr["next_7_days"][0]["title"] == "Evening tablet"
        assert "patient-entered" in cr["next_7_days"][0]["schedule_source"] and "does not mean it was missed" in cr["note"]
