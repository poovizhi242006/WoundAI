"""Care Reminders panel: the schedule engine (one-off and repeating reminders), dashboard, missed-care recovery,
consistency tracker, insights, conflicts, calendar data, care journey and the reminder actions.

Rules this module keeps:
- Every reminder, occurrence and history row belongs to the signed-in patient; every query filters by patient_id and a
  wound id from a form is accepted only if it is theirs.
- Schedules are what the patient entered (for medicines and dressings: from their care team's instructions). Nothing here
  creates, suggests or changes a schedule unless the patient submitted that change.
- An activity counts as completed only when the patient marked it done. One whose time passed without that is
  "awaiting confirmation": never counted as completed, never described as missed.
- Cancelled occurrences are left out of completion percentages. Completion describes recorded activity, not healing.
- Times are wall-clock times in the patient's timezone (Settings, detected from their device).
"""
import calendar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import db
from .models import (REMINDER_KINDS, REMINDER_REPEATS, REMINDER_SOURCES, CareReminder, Patient, ReminderEvent,
                     ReminderOccurrence, UserPreference, Wound)
from .family import active_patient

bp = Blueprint("rem", __name__, url_prefix="/my/care/reminders")

LOOKBACK_DAYS = 7        # repeating reminders: unconfirmed occurrences older than this stay in history only
CONFLICT_MIN = 15        # activities this close together (minutes) are flagged as a possible conflict
WINDOW_BACK, WINDOW_AHEAD = 90, 62
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
KIND_ICONS = {"medication": "pill", "dressing": "bandage", "cleaning": "droplet", "appointment": "calendar",
              "followup": "route", "photo": "camera", "journal": "book", "review": "clipboard", "general": "heart-pulse",
              "custom": "sparkles", "other": "alarm"}
# Colour family per kind (CSS: .cat-<family>); icons always accompany the colour.
KIND_FAMILY = {"medication": "med", "dressing": "dress", "cleaning": "dress", "appointment": "visit", "followup": "visit",
               "review": "visit", "photo": "photo", "journal": "journal", "general": "gen", "custom": "gen", "other": "gen"}
STATE_LABELS = {"done": "Completed", "snoozed": "Snoozed", "upcoming": "Upcoming", "today": "Later today", "due": "Due now",
                "awaiting": "Awaiting confirmation", "cancelled": "Cancelled"}
SAFETY_NOTE = ("Medication and dressing schedules are entered by you from your care team's instructions. WoundScan AI never "
               "sets doses, prescribes medicines or creates dressing schedules.")
CONSISTENCY_NOTE = ("Completion shows the share of scheduled activities you marked as done. An activity without a confirmation "
                    "is not counted as done, but that does not mean it was missed. Cancelled activities are left out. This "
                    "describes your recorded activity only; it is not a measure of how your wound is healing.")


# --------------------------------------------------------------------------- time
def _tz_valid(name):
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except Exception:  # unknown or malformed name
        return False


def tz_for_patient(patient):
    p = UserPreference.query.filter_by(user_id=patient.doctor_id).first() if patient else None
    return p.timezone if p and _tz_valid(p.timezone) else None


def now_for(patient):
    """Current wall-clock time in the patient's timezone (server local time if none is saved)."""
    name = tz_for_patient(patient)
    if name:
        return datetime.now(ZoneInfo(name)).replace(tzinfo=None, microsecond=0)
    return datetime.now().replace(microsecond=0)


def _hm(t):
    return t if t and len(t) == 5 and t[2] == ":" and t.replace(":", "").isdigit() and t < "24:00" and t[3] < "6" else None


def _stamp(d, t=None):
    return (d.isoformat() + (f"T{t}" if t else "")) if d else None


def _fmt_when(d, t=None):
    return d.strftime("%a %d %b %Y") + (f" at {t}" if t else "") if d else "—"


def _dur(delta):
    m = int(delta.total_seconds() // 60)
    if m < 1:
        return "less than a minute"
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} min" if m else f"{h} h"
    d = h // 24
    return f"{d} day{'s' if d != 1 else ''}"


# --------------------------------------------------------------------------- occurrences
class Occ:
    """One scheduled occurrence of a reminder (the only occurrence of a one-off reminder)."""

    def __init__(self, r, key, orig_time, row=None):
        self.r, self.key, self.orig_time, self.row = r, key, orig_time, row
        if r.repeats:
            moved = bool(row and row.moved_on)
            self.on = row.moved_on if moved else key
            self.time = (row.moved_time if moved else orig_time)
            self.moved = moved and (self.on, self.time) != (key, orig_time)
            self.done_at = row.done_at if row else None
            self.snoozed_until = row.snoozed_until if row else None
            self.skipped = bool(row and row.skipped_at)
        else:
            self.on, self.time = r.due_on, r.due_time
            self.moved = bool(r.original_due_on) and (r.original_due_on, r.original_due_time) != (r.due_on, r.due_time)
            self.done_at, self.snoozed_until = r.done_at, r.snoozed_until
            self.skipped = r.lifecycle == "cancelled"

    # attribute names shared with CareReminder, so templates written for reminders keep working
    title = property(lambda s: s.r.title)
    kind = property(lambda s: s.r.kind)
    kind_label = property(lambda s: s.r.kind_label)
    wound = property(lambda s: s.r.wound)
    notes = property(lambda s: s.r.notes)
    id = property(lambda s: s.r.id)
    due_on = property(lambda s: s.on)
    due_time = property(lambda s: s.time)

    @property
    def ident(self):
        return f"{self.r.id}:{self.key.isoformat()}"

    @property
    def at(self):
        """Scheduled moment (end of day for untimed activities)."""
        if self.time:
            h, m = map(int, self.time.split(":"))
            return datetime.combine(self.on, datetime.min.time()).replace(hour=h, minute=m)
        return datetime.combine(self.on, datetime.max.time()).replace(microsecond=0)

    @property
    def sort_key(self):
        return (self.on, self.time or "", self.r.id, self.key)

    def state(self, now):
        if self.done_at:
            return "done"
        if self.skipped:
            return "cancelled"
        if self.snoozed_until and self.snoozed_until > now:
            return "snoozed"
        today = now.date()
        if self.on > today:
            return "upcoming"
        if self.on < today:
            return "awaiting"
        return "due" if self.time and self.time <= now.strftime("%H:%M") else "today"

    def label(self, now):
        st = self.state(now)
        if st == "snoozed":
            return f"Snoozed until {self.snoozed_until.strftime('%H:%M') if self.snoozed_until.date() == now.date() else self.snoozed_until.strftime('%d %b, %H:%M')}"
        if st == "today" and not self.time:
            return "Today"
        return STATE_LABELS[st]

    def counted(self, now):
        """Included in completion figures: its time has come (or it was done) and it was not cancelled."""
        st = self.state(now)
        return st == "done" or (st in ("due", "awaiting", "snoozed") and self.on <= now.date())

    def remaining(self, now):
        if self.state(now) in ("done", "cancelled"):
            return ""
        if not self.time:
            days = (self.on - now.date()).days
            return "today" if days == 0 else (f"in {days} day{'s' if days != 1 else ''}" if days > 0 else "")
        delta = self.at - now
        if delta.total_seconds() >= 0:
            return "in " + _dur(delta)
        return "scheduled " + _dur(-delta) + " ago"

    def json(self, now):
        r, w = self.r, self.r.wound
        return {"id": self.ident, "rid": r.id, "key": self.key.isoformat(), "on": self.on.isoformat(), "time": self.time,
                "orig_on": self.key.isoformat(), "orig_time": self.orig_time, "moved": self.moved, "title": r.title,
                "description": r.description or "", "notes": r.notes or "", "kind": r.kind, "kind_label": r.kind_label,
                "icon": KIND_ICONS.get(r.kind, "alarm"), "family": KIND_FAMILY.get(r.kind, "gen"),
                "wound_id": r.wound_id, "wound": w.label if w else "",
                "wound_healed": bool(w and w.status == "healed"),
                "state": self.state(now), "label": self.label(now), "remaining": self.remaining(now), "repeats": r.repeats,
                "repeat_label": r.repeat_label, "source": r.source or "self", "lifecycle": r.lifecycle,
                "snoozed_until": self.snoozed_until.isoformat(timespec="minutes") if self.snoozed_until else None,
                "done_at": self.done_at.isoformat(timespec="minutes") if self.done_at else None}


def _monday(d):
    return d - timedelta(days=d.weekday())


def _pause_spans(r):
    spans = []
    for e in r.events:
        if e.action == "resumed" and e.from_at and e.to_at:
            spans.append((date.fromisoformat(e.from_at[:10]), date.fromisoformat(e.to_at[:10])))
    if r.lifecycle == "paused" and r.paused_on:
        spans.append((r.paused_on, date.max))
    return spans


def series_dates(r, start, end):
    """Dates a repeating reminder schedules between start and end (inclusive), honouring end date, pauses and
    cancellation. Dates before the day the reminder was created are not generated."""
    first = r.due_on
    lo = max(first, start, (r.created_at.date() if r.created_at else first))
    hi = end
    if r.end_on:
        hi = min(hi, r.end_on)
    if r.lifecycle == "cancelled" and r.cancelled_at:
        hi = min(hi, r.cancelled_at.date() - timedelta(days=1))
    if lo > hi:
        return []
    spans = _pause_spans(r)
    paused = lambda d: any(a <= d < b for a, b in spans)
    rep, out = r.repeat or "none", []
    if rep == "monthly":
        y, m = lo.year, lo.month
        while (y, m) <= (hi.year, hi.month):
            d = date(y, m, min(first.day, calendar.monthrange(y, m)[1]))
            if lo <= d <= hi and not paused(d):
                out.append(d)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out
    n = max(1, r.repeat_every or 1)
    days = set(r.weekdays or [first.weekday()])
    d = lo
    while d <= hi:
        ok = (rep == "daily" or (rep == "interval" and (d - first).days % n == 0) or (rep == "weekly" and d.weekday() in days))
        if ok and not paused(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def reminders_of(patient):
    return CareReminder.query.filter_by(patient_id=patient.id, archived=False).order_by(CareReminder.id).all()


def occurrences(patient, start, end, reminders=None):
    """Every occurrence whose (current) date falls between start and end, sorted by date and time."""
    rems = reminders if reminders is not None else reminders_of(patient)
    ids = [r.id for r in rems if r.repeats and r.id]
    rows = {}
    if ids:
        for row in ReminderOccurrence.query.filter(ReminderOccurrence.patient_id == patient.id,
                                                   ReminderOccurrence.reminder_id.in_(ids)).all():
            rows.setdefault(row.reminder_id, {})[row.occ_date] = row
    out = []
    for r in rems:
        if not r.repeats:
            o = Occ(r, r.original_due_on or r.due_on, r.original_due_time if r.original_due_on else r.due_time)
            if start <= o.on <= end:
                out.append(o)
            continue
        mine = rows.get(r.id, {})
        made = set()
        for d in series_dates(r, start - timedelta(days=WINDOW_BACK), end + timedelta(days=WINDOW_BACK)):
            row = mine.get(d)
            o = Occ(r, d, row.occ_time if row else r.due_time, row)
            made.add(d)
            if start <= o.on <= end:
                out.append(o)
        for d, row in mine.items():  # confirmed occurrences outside the current schedule (e.g. before a pause)
            if d not in made and row.done_at:
                o = Occ(r, d, row.occ_time, row)
                if start <= o.on <= end:
                    out.append(o)
    return sorted(out, key=lambda o: o.sort_key)


def find_occurrence(r, key):
    """The occurrence of reminder r scheduled for `key`, or None if r schedules nothing that day."""
    if not r.repeats:
        k = r.original_due_on or r.due_on
        return Occ(r, k, r.original_due_time if r.original_due_on else r.due_time) if key in (None, k) else None
    if key is None:
        return None
    row = ReminderOccurrence.query.filter_by(reminder_id=r.id, occ_date=key).first()
    if row:
        return Occ(r, key, row.occ_time, row)
    if key in series_dates(r, key, key):
        return Occ(r, key, r.due_time)
    return None


# --------------------------------------------------------------------------- views of the schedule
def needs_attention(occs, now):
    """Unconfirmed activities whose time has come: due now, or from earlier days (repeating reminders: last 7 days)."""
    today = now.date()
    return [o for o in occs if o.state(now) in ("due", "awaiting")
            and o.r.lifecycle != "paused" and (not o.r.repeats or o.on >= today - timedelta(days=LOOKBACK_DAYS))]


def next_activity(occs, now):
    live = [o for o in occs if o.state(now) in ("due", "today", "upcoming", "snoozed") and o.on >= now.date()]
    due = [o for o in live if o.state(now) == "due"]
    if due:
        return due[0]
    ahead = sorted((o for o in live if o.state(now) != "due"), key=lambda o: (o.at if o.state(now) != "snoozed" else o.snoozed_until, o.r.id))
    timed_ahead = [o for o in ahead if o.at >= now or o.state(now) == "snoozed"]
    return timed_ahead[0] if timed_ahead else (ahead[0] if ahead else None)


def conflicts(occs, now, days=30):
    """Clusters of timed, open activities on the same day scheduled within CONFLICT_MIN minutes of each other."""
    horizon = now.date() + timedelta(days=days)
    open_ = [o for o in occs if o.time and now.date() <= o.on <= horizon and o.state(now) not in ("done", "cancelled")
             and o.r.lifecycle == "active"]
    return _clusters(open_)


def _mins(t):
    h, m = map(int, t.split(":"))
    return h * 60 + m


def _clusters(items):
    by_day, out = {}, []
    for o in items:
        by_day.setdefault(o.on, []).append(o)
    for d in sorted(by_day):
        day = sorted(by_day[d], key=lambda o: o.time)
        cur = [day[0]]
        for o in day[1:]:
            if _mins(o.time) - _mins(cur[-1].time) < CONFLICT_MIN:
                cur.append(o)
            else:
                if len({x.r.id for x in cur}) > 1:
                    out.append({"date": d, "items": cur})
                cur = [o]
        if len({x.r.id for x in cur}) > 1:
            out.append({"date": d, "items": cur})
    return out


def _rate(done, total):
    return round(100 * done / total) if total else None


def consistency(occs, now):
    today = now.date()
    counted = [o for o in occs if o.on <= today and o.counted(now)]

    def summary(items):
        done = sum(1 for o in items if o.state(now) == "done")
        snoozed = sum(1 for o in items if o.state(now) == "snoozed")
        return {"done": done, "total": len(items), "awaiting": len(items) - done - snoozed, "snoozed": snoozed,
                "rate": _rate(done, len(items))}

    def between(a, b):
        return [o for o in counted if a <= o.on <= b]

    days = []
    for i in range(27, -1, -1):
        d = today - timedelta(days=i)
        s = summary([o for o in counted if o.on == d])
        s.update(date=d, label=d.strftime("%a %d %b"), short=d.strftime("%d"), wd=d.strftime("%a")[0])
        days.append(s)
    peak = max([d["total"] for d in days] + [1])
    month_start = today.replace(day=1)
    prev_end = month_start - timedelta(days=1)
    week, prev_week = summary(between(today - timedelta(days=6), today)), summary(between(today - timedelta(days=13), today - timedelta(days=7)))
    month, prev_month = summary(between(month_start, today)), summary(between(prev_end.replace(day=1), prev_end))
    last30 = summary(between(today - timedelta(days=29), today))
    cats, wounds = {}, {}
    for o in counted:
        cats.setdefault(o.r.kind, []).append(o)
        wounds.setdefault(o.r.wound_id, []).append(o)
    by_cat = sorted(({"kind": k, "label": REMINDER_KINDS.get(k, "Other"), "icon": KIND_ICONS.get(k, "alarm"),
                      "family": KIND_FAMILY.get(k, "gen"), **summary(v)} for k, v in cats.items()), key=lambda x: (-x["total"], x["label"]))
    wmap = {o.r.wound_id: o.r.wound for o in counted}
    by_wound = sorted(({"wound_id": wid, "label": (wmap[wid].label if wmap.get(wid) else "Not linked to a wound"),
                        "healed": bool(wmap.get(wid) and wmap[wid].status == "healed"), **summary(v)}
                       for wid, v in wounds.items()), key=lambda x: (x["wound_id"] is None, -x["total"]))
    eight = between(today - timedelta(days=55), today)
    by_wd = []
    for i, name in enumerate(WEEKDAY_NAMES):
        s = summary([o for o in eight if o.on.weekday() == i])
        s.update(name=name, short=name[:3])
        by_wd.append(s)
    run, d = 0, today
    per_day = {}
    for o in counted:
        per_day.setdefault(o.on, []).append(o)
    if per_day.get(today) and any(o.state(now) != "done" for o in per_day[today]):
        d = today - timedelta(days=1)  # today still has open activities: count from yesterday
    elif not per_day.get(today):
        d = today - timedelta(days=1)
    while d in per_day and all(o.state(now) == "done" for o in per_day[d]):
        run += 1
        d -= timedelta(days=1)
    return {"days": days, "peak": peak, "week": week, "prev_week": prev_week, "month": month, "prev_month": prev_month,
            "last30": last30, "all": summary(counted), "by_cat": by_cat, "by_wound": by_wound, "by_wd": by_wd,
            "run": run, "has_data": bool(counted), "month_name": today.strftime("%B"), "prev_month_name": prev_end.strftime("%B")}


def insights(c, attention, upcoming_n):
    """Plain descriptions of the recorded reminder history. Never a medical conclusion."""
    out = []
    if not c["has_data"]:
        return out
    done_cats = [x for x in c["by_cat"] if x["done"]]
    if done_cats:
        top = max(done_cats, key=lambda x: (x["done"], x["rate"] or 0))
        out.append(("trophy", "Most often completed",
                    f"{top['label']}: {top['done']} of {top['total']} scheduled activit{'y' if top['total'] == 1 else 'ies'} marked done in the last {WINDOW_BACK} days."))
    if attention:
        out.append(("alert", "Awaiting confirmation",
                    f"{len(attention)} activit{'y is' if len(attention) == 1 else 'ies are'} waiting for you to confirm, reschedule or cancel."))
    pend = [x for x in c["by_cat"] if x["awaiting"]]
    if pend:
        top = max(pend, key=lambda x: x["awaiting"])
        out.append(("clipboard", "Most pending acknowledgements",
                    f"{top['label']} has {top['awaiting']} activit{'y' if top['awaiting'] == 1 else 'ies'} without a confirmation."))
    wd = [x for x in c["by_wd"] if x["total"] >= 2]
    if len(wd) >= 3:
        best, worst = max(wd, key=lambda x: (x["rate"], x["total"])), min(wd, key=lambda x: (x["rate"], -x["total"]))
        if best["rate"] != worst["rate"]:
            out.append(("calendar", "Weekly pattern",
                        f"Over the last 8 weeks, {best['name']}s had the highest recorded completion ({best['rate']}%) and "
                        f"{worst['name']}s the lowest ({worst['rate']}%)."))
    w, pw = c["week"], c["prev_week"]
    if w["total"] >= 3 and pw["total"] >= 3 and w["rate"] != pw["rate"]:
        up = w["rate"] > pw["rate"]
        out.append(("trend-up" if up else "trend-down", "Change this week",
                    f"Recorded completion {'rose' if up else 'fell'} from {pw['rate']}% in the previous 7 days to {w['rate']}% in the last 7 days."))
    m, pm = c["month"], c["prev_month"]
    if m["total"] >= 3 and pm["total"] >= 3:
        out.append(("chart", "Monthly trend",
                    f"{c['month_name']} so far: {m['rate']}% ({m['done']} of {m['total']}). {c['prev_month_name']}: {pm['rate']}% ({pm['done']} of {pm['total']})."))
    if c["run"] >= 2:
        out.append(("check-circle", "Fully confirmed days", f"Every scheduled activity was marked done on each of the last {c['run']} days."))
    if upcoming_n:
        out.append(("clock", "Coming up", f"{upcoming_n} activit{'y is' if upcoming_n == 1 else 'ies are'} scheduled in the next 7 days."))
    return out


def journey(occs, rems, now):
    """Care journey timeline: occurrences (with their own history) plus reminder-level events, newest first."""
    hist = {}
    for r in rems:
        for e in r.events:
            hist.setdefault((r.id, e.occ_date), []).append(e)
    items = []
    for o in occs:
        if o.on > now.date() + timedelta(days=30):
            continue
        j = o.json(now)
        j["history"] = [{"label": e.label, "at": e.created_at.strftime("%d %b %Y, %H:%M"), "detail": e.detail or ""}
                        for e in hist.get((o.r.id, o.key), [])]
        if not o.r.repeats:
            j["history"] = [{"label": e.label, "at": e.created_at.strftime("%d %b %Y, %H:%M"), "detail": e.detail or ""}
                            for e in hist.get((o.r.id, None), [])] + j["history"]
        items.append(j)
    for r in rems:
        if not r.repeats:
            continue
        for e in hist.get((r.id, None), []):
            if e.action in ("created", "paused", "resumed", "cancelled", "restored", "continued", "edited"):
                items.append({"id": f"e{e.id}", "event": True, "rid": r.id, "title": r.title, "kind": r.kind, "kind_label": r.kind_label,
                              "icon": KIND_ICONS.get(r.kind, "alarm"), "family": KIND_FAMILY.get(r.kind, "gen"),
                              "wound_id": r.wound_id, "wound": r.wound.label if r.wound else "",
                              "on": e.created_at.date().isoformat(), "time": e.created_at.strftime("%H:%M"),
                              "state": {"cancelled": "cancelled", "paused": "snoozed"}.get(e.action, "event"),
                              "label": e.label, "detail": e.detail or "", "history": []})
    items.sort(key=lambda j: (j["on"], j.get("time") or ""), reverse=True)
    return items


def panel(patient, now):
    """Everything the Care Reminders page shows, computed from the patient's saved reminders."""
    today = now.date()
    rems = reminders_of(patient)
    occs = occurrences(patient, today - timedelta(days=WINDOW_BACK), today + timedelta(days=WINDOW_AHEAD), rems)
    todays = [o for o in occs if o.on == today]
    attention = needs_attention(occs, now)
    snoozed = [o for o in occs if o.state(now) == "snoozed"]
    week_ahead = [o for o in occs if o.state(now) in ("upcoming", "today") and o.on <= today + timedelta(days=7)]
    c = consistency(occs, now)
    nxt = next_activity(occs, now)
    stale = sum(1 for o in occs if o.r.repeats and o.state(now) == "awaiting" and o.on < today - timedelta(days=LOOKBACK_DAYS))
    nexts = {}
    for o in occs:
        if o.on >= today and o.state(now) not in ("done", "cancelled") and o.r.id not in nexts:
            nexts[o.r.id] = o
    return {
        "rems": rems, "occs": occs, "today_list": todays, "attention": attention, "snoozed": snoozed, "next": nxt,
        "stats": {"today": sum(1 for o in todays if o.state(now) != "cancelled"),
                  "today_done": sum(1 for o in todays if o.state(now) == "done"),
                  "pending": len(attention) + len(snoozed), "attention": len(attention), "snoozed": len(snoozed),
                  "upcoming": len(week_ahead), "week_done": c["week"]["done"]},
        "consistency": c, "insights": insights(c, attention, len(week_ahead)), "conflicts": conflicts(occs, now),
        "stale": stale, "next_by_rem": nexts, "journey": journey(occs, rems, now),
    }


def alert_occurrences(patient, prefs, now):
    """Activities that should show as a reminder alert right now (in-app banner and browser notification),
    following Settings > Notifications (alerts on, kinds, quiet hours, snooze) and each reminder's own alert switch."""
    from .settings import in_quiet_hours

    if not patient or not prefs or not prefs.in_app_alerts:
        return []
    if prefs.alerts_snoozed_until and prefs.alerts_snoozed_until > now:
        return []
    if in_quiet_hours(prefs, now):
        return []
    today, hhmm = now.date(), now.strftime("%H:%M")
    occs = occurrences(patient, today - timedelta(days=WINDOW_BACK), today)
    out = []
    for o in occs:
        st = o.state(now)
        if st not in ("due", "awaiting", "today") or o.r.lifecycle != "active" or o.r.notify is False or not prefs.reminds(o.r.kind):
            continue
        if o.r.repeats and o.on < today - timedelta(days=LOOKBACK_DAYS):
            continue
        if st == "today":  # later today: timed ones wait for their time; untimed ones alert from the preferred time
            if o.time or (prefs.reminder_time and hhmm < prefs.reminder_time):
                continue
        o.alert_label = "due today" if o.on == today else ("date passed, awaiting confirmation" if not o.r.repeats else
                                                           "awaiting confirmation · " + o.on.strftime("%d %b"))
        out.append(o)
    return out


# --------------------------------------------------------------------------- page
def render_panel(patient, suggestions):
    from .settings import prefs_for

    if not patient:
        return render_template("portal/reminders.html", patient=None, kinds=REMINDER_KINDS)
    now = now_for(patient)
    data = panel(patient, now)
    prefs = prefs_for(current_user)
    payload = {"now": now.isoformat(timespec="minutes"), "today": now.date().isoformat(),
               "occs": [o.json(now) for o in data["occs"]], "journey": data["journey"],
               "wounds": [{"id": w.id, "label": w.label, "healed": w.status == "healed"} for w in patient.wounds],
               "kinds": REMINDER_KINDS, "icons": KIND_ICONS, "families": KIND_FAMILY,
               "voice_lang": prefs.voice_lang if prefs else "en", "tz": tz_for_patient(patient),
               "browser_alerts": bool(prefs and prefs.browser_alerts)}
    rem_json = {r.id: {"id": r.id, "title": r.title, "description": r.description or "", "kind": r.kind,
                       "wound_id": r.wound_id or "", "due_on": r.due_on.isoformat(), "due_time": r.due_time or "",
                       "repeat": r.repeat or "none", "repeat_every": r.repeat_every or 1, "repeat_days": r.weekdays,
                       "end_on": r.end_on.isoformat() if r.end_on else "", "notes": r.notes or "", "source": r.source or "self",
                       "notify": r.notify is not False, "repeats": r.repeats} for r in data["rems"]}
    return render_template("portal/reminders.html", patient=patient, now=now, today=now.date(), d=data, payload=payload,
                           rem_json=rem_json, kinds=REMINDER_KINDS, repeats=REMINDER_REPEATS, sources=REMINDER_SOURCES,
                           icons=KIND_ICONS, families=KIND_FAMILY, suggestions=suggestions, prefs=prefs,
                           safety_note=SAFETY_NOTE, consistency_note=CONSISTENCY_NOTE, tz=tz_for_patient(patient),
                           lookback=LOOKBACK_DAYS, conflict_min=CONFLICT_MIN, now_dt=now)


# --------------------------------------------------------------------------- form handling (create / edit)
def _patient():
    if current_user.role != "patient":
        abort(403)
    p = active_patient()
    if p is None:
        abort(404)
    return p


def _own(rid, patient):
    r = db.session.get(CareReminder, rid)
    if r is None or r.patient_id != patient.id or r.archived:
        abort(404)
    return r


def _date(v):
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def read_fields(form, patient, base=None):
    """Validated reminder fields from a submitted form, or (None, error message)."""
    f = {}
    f["title"] = (form.get("title") or "").strip()[:160]
    f["description"] = (form.get("description") or "").strip()[:1000] or None
    f["notes"] = (form.get("notes") or "").strip()[:1000] or None
    kind = form.get("kind") or "other"
    f["kind"] = kind if kind in REMINDER_KINDS else "other"
    wid = form.get("wound_id", type=int)
    if wid:
        w = db.session.get(Wound, wid)
        if not w or w.patient_id != patient.id:
            abort(404)
        f["wound_id"] = w.id
    else:
        f["wound_id"] = None
    f["due_on"] = _date(form.get("due_on"))
    raw_t = (form.get("due_time") or "").strip()[:5]
    f["due_time"] = _hm(raw_t)
    if raw_t and not f["due_time"]:
        return None, "Enter the time as HH:MM."
    rep = form.get("repeat") or "none"
    f["repeat"] = rep if rep in REMINDER_REPEATS else "none"
    raw_every = (form.get("repeat_every") or "").strip()
    every = int(raw_every) if raw_every.isdigit() else (1 if not raw_every else 0)
    if f["repeat"] == "interval" and not 1 <= every <= 60:
        return None, "Choose a repeat interval between 1 and 60 days."
    f["repeat_every"] = every if f["repeat"] == "interval" else 1
    days = sorted({int(x) for x in form.getlist("repeat_days") if str(x).isdigit() and int(x) < 7})
    f["repeat_days"] = ",".join(map(str, days)) if f["repeat"] == "weekly" and days else None
    f["end_on"] = _date(form.get("end_on")) if f["repeat"] != "none" else None
    src = form.get("source") or "self"
    f["source"] = src if src in REMINDER_SOURCES else "self"
    # The panel's form sends notify_present with the checkbox; older forms (Treatment Tracker, journal) leave alerts on.
    if "notify_present" in form:
        f["notify"] = form.get("notify") == "1"
    else:
        f["notify"] = True if base is None else base.notify is not False
    if not f["title"]:
        return None, "Give the reminder a title."
    if not f["due_on"]:
        return None, "Choose a valid date."
    if f["end_on"] and f["end_on"] < f["due_on"]:
        return None, "The end date can't be before the start date."
    if form.get("end_on") and f["repeat"] != "none" and not f["end_on"]:
        return None, "Choose a valid end date."
    return f, None


SCHEDULE_FIELDS = ("due_on", "due_time", "repeat", "repeat_every", "repeat_days", "end_on")


def _schedule_text(r):
    s = _fmt_when(r.due_on, r.due_time)
    return s if not r.repeats else f"{r.repeat_label} from {s}" + (f" until {r.end_on.strftime('%d %b %Y')}" if r.end_on else "")


def log(r, action, detail="", occ=None, frm=None, to=None):
    db.session.add(ReminderEvent(reminder_id=r.id, patient_id=r.patient_id, occ_date=occ, action=action, from_at=frm,
                                 to_at=to, detail=(detail or "")[:300]))


def candidate(f, patient, now):
    """An unsaved reminder with these fields (used to look for conflicts before saving)."""
    r = CareReminder(patient_id=patient.id, title=f["title"] or "This reminder", kind=f["kind"], wound_id=f["wound_id"],
                     due_on=f["due_on"], due_time=f["due_time"], repeat=f["repeat"], repeat_every=f["repeat_every"],
                     repeat_days=f["repeat_days"], end_on=f["end_on"], status="active", created_at=now)
    return r


def conflicts_for(patient, cand, now, exclude_id=None, days=30):
    if not cand.due_time:
        return []
    today = now.date()
    end = today + timedelta(days=days)
    others = [r for r in reminders_of(patient) if r.id != exclude_id and r.lifecycle == "active"]
    existing = [o for o in occurrences(patient, today, end, others) if o.time and o.state(now) not in ("done", "cancelled")]
    if cand.repeats:
        mine = [Occ(cand, d, cand.due_time) for d in series_dates(cand, today, end)]
    else:
        mine = [Occ(cand, cand.due_on, cand.due_time)] if today <= cand.due_on <= end else []
    groups, seen = {}, set()   # one line per other reminder and time, however many days overlap
    by_day = {}
    for o in existing:
        by_day.setdefault(o.on, []).append(o)
    for m in mine:
        if m.at < now:
            continue
        for o in by_day.get(m.on, []):
            if abs(_mins(o.time) - _mins(m.time)) < CONFLICT_MIN and o.ident not in seen:
                seen.add(o.ident)
                g = groups.setdefault((o.r.id, o.time), {"date": o.on.isoformat(), "date_label": o.on.strftime("%a %d %b"), "time": o.time,
                                                         "title": o.title, "kind_label": o.kind_label, "rid": o.r.id,
                                                         "wound": o.wound.label if o.wound else "", "days": 0})
                g["days"] += 1
    return sorted(groups.values(), key=lambda g: (g["date"], g["time"]))[:8]


@bp.post("/check")
@login_required
def check_conflicts():
    """Possible time conflicts for a reminder that is being created or edited. Nothing is saved or changed."""
    p = _patient()
    now = now_for(p)
    f, err = read_fields(request.form, p)
    if err:
        return jsonify(conflicts=[], error=err)
    found = conflicts_for(p, candidate(f, p, now), now, exclude_id=request.form.get("rid", type=int))
    return jsonify(conflicts=found, window_min=CONFLICT_MIN)


def create_from_form(p, now, f, src_kind=None, src_id=None):
    r = CareReminder(patient_id=p.id, tz=tz_for_patient(p), status="active", created_at=now, updated_at=now,
                     source_kind=src_kind, source_id=src_id, **f)
    db.session.add(r)
    db.session.flush()
    log(r, "created", _schedule_text(r), to=_stamp(r.due_on, r.due_time))
    return r


@bp.post("/<int:rid>/edit")
@login_required
def edit(rid):
    """Save changes to a reminder. A new schedule for a repeating reminder that has already started continues as a new
    series from today, so the activities already scheduled (and their confirmations) stay in history unchanged."""
    p = _patient()
    r = _own(rid, p)
    now = now_for(p)
    f, err = read_fields(request.form, p, base=r)
    if err:
        flash(err, "error")
        return _back()
    today = now.date()
    old_sched = _schedule_text(r)
    sched_changed = any(getattr(r, k) != f[k] for k in SCHEDULE_FIELDS)
    if r.repeats and sched_changed and r.due_on < today and series_dates(r, r.due_on, today - timedelta(days=1)):
        new = CareReminder(patient_id=p.id, tz=tz_for_patient(p), status="active", created_at=now, updated_at=now,
                           parent_id=r.id, source_kind=r.source_kind, source_id=r.source_id, **f)
        if new.repeats and new.due_on < today:
            new.due_on = today
        db.session.add(new)
        db.session.flush()
        r.end_on = today - timedelta(days=1)
        for row in list(r.occurrences):
            if row.occ_date >= today and not row.done_at:
                db.session.delete(row)
        log(r, "continued", f"Schedule changed from “{old_sched}” to “{_schedule_text(new)}”. Earlier activities stay here.")
        log(new, "created", f"Continues an earlier reminder with a new schedule: {_schedule_text(new)}", to=_stamp(new.due_on, new.due_time))
        if new.lifecycle == "active" and r.lifecycle == "paused":
            new.status, new.paused_on = "paused", today
        db.session.commit()
        flash("Reminder updated. The new schedule starts today; earlier activities keep their original schedule in history.", "success")
        return _back()
    changed = [k for k in f if getattr(r, k) != f[k]]
    if not r.repeats and f["repeat"] == "none" and ("due_on" in changed or "due_time" in changed):
        if not r.original_due_on:
            r.original_due_on, r.original_due_time = r.due_on, r.due_time
        r.snoozed_until = None
    for k, v in f.items():
        setattr(r, k, v)
    if r.repeats:
        r.original_due_on = r.original_due_time = None
    r.updated_at = now
    if changed:
        log(r, "edited", ("Schedule: " + old_sched + " → " + _schedule_text(r)) if sched_changed else
            "Changed: " + ", ".join(k.replace("_", " ") for k in changed if k not in SCHEDULE_FIELDS))
    db.session.commit()
    flash("Reminder updated." if changed else "No changes to save.", "success" if changed else "info")
    return _back()


# --------------------------------------------------------------------------- actions
def _back():
    nxt = request.form.get("next") or ""
    if nxt.startswith("/my/") and "//" not in nxt and "\\" not in nxt:
        return redirect(nxt)
    return redirect(url_for("portal.reminders"))


def _reply(ok, msg, status=200):
    if request.accept_mimetypes.best == "application/json" or request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=ok, message=msg), (status if not ok else 200)
    flash(msg, "success" if ok else "error")
    return _back()


def _row(r, o):
    row = o.row
    if row is None:
        row = ReminderOccurrence(reminder_id=r.id, patient_id=r.patient_id, occ_date=o.key, occ_time=o.orig_time)
        db.session.add(row)
        o.row = row
    row.updated_at = datetime.now()
    return row


SERIES_ACTIONS = ("pause", "resume", "cancel", "restore")


@bp.post("/<int:rid>/act")
@login_required
def act(rid):
    """One change the patient asked for: done / not done, snooze, reschedule, cancel this time, pause, resume,
    cancel or restore. Rescheduling changes this reminder (no duplicate is created) and keeps the original in history."""
    p = _patient()
    r = _own(rid, p)
    now = now_for(p)
    a = request.form.get("action") or ""
    if a in SERIES_ACTIONS:
        return _series_action(r, a, now)
    key = _date(request.form.get("occ"))
    o = find_occurrence(r, key)
    if o is None:
        return _reply(False, "That activity isn't on this reminder's schedule.", 404)
    when = _fmt_when(o.on, o.time)
    if a == "done":
        if o.state(now) == "cancelled":
            return _reply(False, "This activity was cancelled. Restore it first.", 400)
        stamp = now
        if r.repeats:
            _row(r, o).done_at, o.row.snoozed_until = stamp, None
        else:
            r.done_at, r.snoozed_until = stamp, None
        log(r, "completed", f"Marked done on {now.strftime('%d %b %Y at %H:%M')}", occ=o.key if r.repeats else None)
        msg = f"“{r.title}” marked as done."
    elif a == "undone":
        if r.repeats:
            _row(r, o).done_at = None
        else:
            r.done_at = None
        log(r, "uncompleted", "The done mark was removed", occ=o.key if r.repeats else None)
        msg = f"“{r.title}” is no longer marked as done."
    elif a == "snooze":
        mins = request.form.get("minutes", type=int)
        until = None
        if mins in (15, 30, 60):
            until = now + timedelta(minutes=mins)
        elif request.form.get("until"):
            try:
                until = datetime.fromisoformat(request.form["until"][:16])
            except ValueError:
                until = None
            if not until or until <= now or until > now + timedelta(days=7):
                return _reply(False, "Choose a snooze time later than now and within the next 7 days.", 400)
        else:
            return _reply(False, "Choose how long to snooze.", 400)
        if o.state(now) in ("done", "cancelled"):
            return _reply(False, "Only open activities can be snoozed.", 400)
        if r.repeats:
            _row(r, o).snoozed_until = until
        else:
            r.snoozed_until = until
        log(r, "snoozed", f"Snoozed until {until.strftime('%d %b %Y, %H:%M')}. The schedule is unchanged.",
            occ=o.key if r.repeats else None, frm=_stamp(o.on, o.time), to=until.isoformat(timespec="minutes"))
        msg = f"Snoozed until {until.strftime('%H:%M' if until.date() == now.date() else '%a %d %b, %H:%M')}. The schedule itself is unchanged."
    elif a == "unsnooze":
        if r.repeats:
            _row(r, o).snoozed_until = None
        else:
            r.snoozed_until = None
        log(r, "unsnoozed", "", occ=o.key if r.repeats else None)
        msg = "Snooze removed."
    elif a == "reschedule":
        on = _date(request.form.get("on"))
        raw_t = (request.form.get("time") or "").strip()[:5]
        t = _hm(raw_t) if raw_t else o.time
        if not on or (raw_t and not t):
            return _reply(False, "Choose a valid new date and time.", 400)
        new_at = datetime.combine(on, datetime.min.time()).replace(hour=int(t[:2]), minute=int(t[3:])) if t else datetime.combine(on, datetime.max.time())
        if new_at < now:
            return _reply(False, "Choose a new time later than now.", 400)
        if o.state(now) in ("done", "cancelled"):
            return _reply(False, "Only open activities can be rescheduled.", 400)
        if r.repeats:
            row = _row(r, o)
            row.moved_on, row.moved_time, row.snoozed_until = on, t, None
        else:
            if not r.original_due_on:
                r.original_due_on, r.original_due_time = r.due_on, r.due_time
            r.due_on, r.due_time, r.snoozed_until = on, t, None
        log(r, "rescheduled", f"Moved from {when} to {_fmt_when(on, t)}" + (" (this time only)" if r.repeats else ""),
            occ=o.key if r.repeats else None, frm=_stamp(o.on, o.time), to=_stamp(on, t))
        msg = f"Rescheduled to {_fmt_when(on, t)}. The original schedule ({when}) is kept in the history."
    elif a == "skip":
        if o.state(now) == "done":
            return _reply(False, "This activity is marked as done.", 400)
        if r.repeats:
            _row(r, o).skipped_at = now
            log(r, "skipped", f"Cancelled for {when} only", occ=o.key)
            msg = f"Cancelled for {when} only. The rest of the schedule is unchanged."
        else:
            return _series_action(r, "cancel", now)
    elif a == "unskip":
        if r.repeats:
            _row(r, o).skipped_at = None
            log(r, "unskipped", f"Restored for {when}", occ=o.key)
            msg = f"Restored for {when}."
        else:
            return _series_action(r, "restore", now)
    else:
        abort(400)
    r.updated_at = now
    db.session.commit()
    return _reply(True, msg)


def _series_action(r, a, now):
    today = now.date()
    if a == "pause":
        if not r.repeats or r.lifecycle != "active":
            return _reply(False, "Only an active repeating reminder can be paused.", 400)
        r.status, r.paused_on = "paused", today
        log(r, "paused", f"Paused from {today.strftime('%d %b %Y')}")
        msg = f"“{r.title}” is paused. No new activities are scheduled until you resume it."
    elif a == "resume":
        if r.lifecycle != "paused":
            return _reply(False, "This reminder isn't paused.", 400)
        log(r, "resumed", f"Resumed on {today.strftime('%d %b %Y')}", frm=(r.paused_on or today).isoformat(), to=today.isoformat())
        r.status, r.paused_on = "active", None
        msg = f"“{r.title}” resumed. Activities are scheduled again from today."
    elif a == "cancel":
        if r.lifecycle == "cancelled":
            return _reply(False, "This reminder is already cancelled.", 400)
        r.status, r.cancelled_at, r.paused_on = "cancelled", now, None
        log(r, "cancelled", "Cancelled. Its history is kept.")
        msg = f"“{r.title}” cancelled. Its history is kept in your care journey."
    else:  # restore
        if r.lifecycle != "cancelled":
            return _reply(False, "This reminder isn't cancelled.", 400)
        r.status, r.cancelled_at = "active", None
        log(r, "restored", "Restored")
        msg = f"“{r.title}” restored."
    r.updated_at = now
    db.session.commit()
    return _reply(True, msg)


# --------------------------------------------------------------------------- JSON
@bp.get("/api/occurrences")
@login_required
def api_occurrences():
    """Calendar data for any date range (at most ~6 months) of the signed-in patient's own reminders."""
    p = _patient()
    now = now_for(p)
    s, e = _date(request.args.get("start")), _date(request.args.get("end"))
    if not s or not e or e < s or (e - s).days > 200:
        return jsonify(error="Choose a valid date range."), 400
    return jsonify(now=now.isoformat(timespec="minutes"), occs=[o.json(now) for o in occurrences(p, s, e)])


@bp.get("/<int:rid>/history")
@login_required
def history(rid):
    p = _patient()
    r = _own(rid, p)
    key = _date(request.args.get("occ"))
    evs = [e for e in r.events if key is None or e.occ_date in (None, key)]
    return jsonify(title=r.title, schedule=_schedule_text(r), events=[
        {"label": e.label, "action": e.action, "at": e.created_at.strftime("%d %b %Y, %H:%M"), "detail": e.detail or "",
         "occ": e.occ_date.isoformat() if e.occ_date else None} for e in reversed(evs)])


@bp.get("/api/alerts")
@login_required
def api_alerts():
    """Activities that should alert now (browser notifications poll this while WoundScan AI is open)."""
    from .settings import prefs_for

    if current_user.role != "patient":
        return jsonify(alerts=[], enabled=False)
    p = active_patient()
    prefs = prefs_for(current_user)
    if not p:
        return jsonify(alerts=[], enabled=False)
    now = now_for(p)
    items = alert_occurrences(p, prefs, now)
    return jsonify(enabled=bool(prefs and prefs.browser_alerts), now=now.isoformat(timespec="minutes"),
                   alerts=[{"id": o.ident + (f"@{o.snoozed_until.isoformat(timespec='minutes')}" if o.snoozed_until else ""),
                            "title": o.title, "kind": o.kind_label, "when": _fmt_when(o.on, o.time),
                            "wound": o.wound.label if o.wound else "", "state": o.label(now)} for o in items])
