"""Notification centre: one place where a patient sees what happened in their WoundScan AI account.

Rules this module keeps:
- A notification is written only by the request in which its event really happened (a record saved, an analysis
  finished, a report generated or failed, a sign-in, a Care Reminder that became due). Nothing is invented, and
  wording never turns an ordinary reminder into a medical emergency.
- Care Reminders are not rebuilt here: what is due comes from the Care Reminders engine (reminders.alert_occurrences),
  which already follows Settings > Notifications (alerts on/off, reminder kinds, quiet hours, snooze) and each
  reminder's own alert switch. This module only keeps a record of those alerts in the notification centre.
- Every query is limited to the signed-in account (user_id). Patients never see another account's notifications.
- The same event processed twice gives one notification (unique user_id + dedupe_key); a deleted notification stays
  as a hidden row so the event cannot bring it back.
- Delivery is in-app only (this page, the sidebar badge, and the existing Care Reminder banner and browser
  notification while WoundScan AI is open). No e-mail, SMS or push message is sent.
"""
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, session,
                   url_for)
from flask_login import current_user, login_required, user_logged_in

from . import db
from .models import (NOTIFICATION_CATEGORIES, NOTIFICATION_CATEGORY_ICONS, NOTIFICATION_PRIORITIES, CareReminder,
                     JournalEntry, MedicalReport, Medication, Notification, Patient, ScaffoldTreatment, Scan,
                     SupportTicket, Treatment, User, Wound)

bp = Blueprint("notif", __name__, url_prefix="/my/notifications")

SYNC_EVERY = 60          # seconds between automatic Care Reminder syncs for one browser session
LIST_LIMIT = 500         # most recent notifications shown on the page
ENTITY_MODELS = {"scan": Scan, "report": MedicalReport, "journal": JournalEntry, "reminder": CareReminder,
                 "treatment": Treatment, "medication": Medication, "dressing": ScaffoldTreatment, "wound": Wound,
                 "ticket": SupportTicket}


# --------------------------------------------------------------------------- writing notifications
def _safe_url(url):
    return url if isinstance(url, str) and url.startswith("/my/") and "//" not in url and len(url) <= 300 else None


def add(user_id, category, event, title, body="", *, priority="normal", icon=None, patient=None, wound=None,
        entity=None, entity_key=None, url=None, action=None, key=None, refresh=False):
    """Stage a notification in the current database session; the caller commits it together with the event.

    key: the event's identity. If a notification with that key exists already, nothing is added (refresh=False) or
    the existing one is brought up to date, marked unread and moved to the top (refresh=True; used for "updated"
    events so repeated edits of one record don't pile up). refresh="changed" does that only when the text changed
    (a state such as a photo's measurement, which may be processed more than once). Returns the row or None."""
    if category not in NOTIFICATION_CATEGORIES or priority not in NOTIFICATION_PRIORITIES or not user_id:
        return None
    try:
        existing = Notification.query.filter_by(user_id=user_id, dedupe_key=key).first() if key else None
        if existing is not None and not refresh:
            return None
        if existing is not None and refresh == "changed" and                 (existing.event, existing.title, existing.body or "") == (event, title[:160], (body or "")[:500]):
            return None  # the same result processed again: nothing new to tell (and a deleted one stays deleted)
        n = existing or Notification(user_id=user_id, dedupe_key=key)
        n.patient_id = patient.id if patient is not None else n.patient_id
        n.category, n.event, n.priority = category, event, priority
        n.title, n.body = title[:160], (body or "")[:500]
        n.icon = icon or NOTIFICATION_CATEGORY_ICONS.get(category)
        if wound is not None:
            n.wound_id, n.wound_label = wound.id, wound.label
        if entity:
            n.entity_type, n.entity_id = entity
        n.entity_key = entity_key
        n.action_url, n.action_label = _safe_url(url), (action or None) if _safe_url(url) else None
        n.created_at, n.read_at, n.deleted_at = datetime.now(), None, None
        if existing is None:
            db.session.add(n)
        return n
    except Exception:  # noqa: BLE001 - a notification must never stop the event it describes
        current_app.logger.exception("Notification %s could not be staged", event)
        return None


def owner_of(patient):
    """The patient's own login, if the record belongs to a patient account (clinician-held records get none)."""
    if patient is None:
        return None
    u = db.session.get(User, patient.doctor_id)
    return u if u is not None and u.role == "patient" else None


def for_patient(patient, *args, **kwargs):
    u = owner_of(patient)
    return add(u.id, *args, patient=patient, **kwargs) if u else None


def commit_quietly():
    """Commit staged notifications for an event that is already saved; a failure here is logged, never shown."""
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Notification could not be saved")


# --------------------------------------------------------------------------- events
def _code(wound):
    from .reports import wound_code

    return wound_code(wound.id)


def scan_uploaded(scan):
    """A new photo check-in was saved (the scan is committed already)."""
    w = scan.wound
    for_patient(w.patient, "wound", "scan_uploaded", "Wound photo uploaded",
                f"Your photo taken {scan.taken_at:%d %b %Y, %H:%M} was added to {w.label} ({_code(w)}).",
                icon="camera", wound=w, entity=("scan", scan.id), url=f"/my/scans/{scan.id}", action="View photo",
                key=f"scan:{scan.id}:uploaded")
    measurement(scan, stage=False)


def measurement(scan, stage=True):
    """What the analysis of a photo could measure. One notification per photo, brought up to date when a scale is
    confirmed or the outline is corrected later."""
    from .analysis.segmentation import review_message
    from .tracking import is_valid

    w = scan.wound
    when = f"photo taken {scan.taken_at:%d %b %Y}"
    common = dict(wound=w, entity=("scan", scan.id), url=f"/my/scans/{scan.id}", key=f"scan:{scan.id}:measurement",
                  refresh="changed")
    if is_valid(scan) and scan.calibrated:
        for_patient(w.patient, "wound", "measurement_recorded", "Measurement recorded",
                    f"Wound area {scan.area_cm2:.2f} cm² was measured on your {when}, using a confirmed scale.",
                    icon="ruler", action="View measurement", **common)
    elif is_valid(scan):
        for_patient(w.patient, "wound", "measurement_unavailable", "Measurement unavailable",
                    f"The wound outline was found on your {when}, but the photo has no confirmed ruler or sticker "
                    "scale, so no size was recorded. You can confirm a scale on the photo's page.",
                    priority="important", icon="ruler", action="Confirm scale", **common)
    else:
        why = review_message(scan.method) or "The wound outline could not be validated automatically."
        for_patient(w.patient, "wound", "confirmation_required", "Manual confirmation required",
                    f"{why} Draw a box around the wound on your {when} so it can be measured.",
                    priority="action", icon="crosshair", action="Mark the wound", **common)


def ai_analysis(scan):
    w = scan.wound
    for_patient(w.patient, "wound", "ai_analysis", "AI analysis completed",
                f"The AI photo review of your photo taken {scan.taken_at:%d %b %Y} is ready. It is AI-generated, "
                "not an assessment by your doctor or nurse.",
                icon="sparkles", wound=w, entity=("scan", scan.id), url=f"/my/scans/{scan.id}#ai",
                action="Read the review", key=f"scan:{scan.id}:ai", refresh=True)


TREATMENT_TEXT = {
    ("treatment", "created"): "New treatment record saved", ("treatment", "updated"): "Treatment record updated",
    ("treatment", "schedule"): "Treatment schedule updated", ("treatment", "completed"): "Treatment marked as completed",
    ("medication", "created"): "Medication record saved", ("medication", "updated"): "Medication record updated",
    ("dressing", "created"): "Dressing record saved", ("dressing", "updated"): "Dressing record updated",
}
TREATMENT_TAB = {"treatment": ("treatments", "tr", "pill"), "medication": ("medications", "med", "pill"),
                 "dressing": ("dressings", "dr", "bandage")}


def treatment_event(patient, kind, ref, action, summary, wound_id=None):
    """Called from the Treatment Tracker's activity log, inside the same transaction as the change."""
    if kind not in TREATMENT_TAB:
        return
    title = TREATMENT_TEXT.get((kind, action))
    if action in ("archived", "restored"):
        title = f"{kind.capitalize()} record {action}"
    if not title:
        return
    tab, anchor, ic = TREATMENT_TAB[kind]
    wound = db.session.get(Wound, wound_id) if wound_id else None
    for_patient(patient, "treatment", f"{kind}_{action}", title, f"{summary}. Saved in your Treatment Tracker.",
                icon=ic, wound=wound, entity=(kind, ref), url=f"/my/treatments?tab={tab}#{anchor}-{ref}",
                action="Open in Treatment Tracker", key=f"care:{kind}:{ref}:{action}", refresh=action != "created")


def journal_saved(entry, new):
    w = entry.wound
    day = entry.entry_date or entry.created_at
    for_patient(db.session.get(Patient, entry.patient_id), "journal", "journal_saved" if new else "journal_updated",
                "Daily journal entry saved" if new else "Journal entry updated",
                f"Your journal entry for {day:%d %b %Y}{' about ' + w.label if w else ''} was "
                f"{'saved' if new else 'updated'}.",
                icon="book", wound=w, entity=("journal", entry.id), url=f"/my/journal/{entry.id}", action="Open entry",
                key=f"journal:{entry.id}:{'saved' if new else 'updated'}", refresh=not new)


def report_ready(report):
    w = report.wound
    for_patient(report.patient, "report", "report_ready", "Medical report ready",
                f"Report {report.report_no} (version {report.version}) for {w.label} was generated. "
                "It is ready to view or download as a PDF.",
                icon="report", wound=w, entity=("report", report.id), url=f"/my/reports/{report.id}",
                action="View report", key=f"report:{report.id}")


def report_failed(wound):
    for_patient(wound.patient, "report", "report_failed", "Report could not be generated",
                f"The medical report for {wound.label} could not be created and nothing was saved. "
                "You can try again from Medical Reports.",
                priority="important", icon="error", wound=wound, url="/my/reports", action="Go to Medical Reports",
                key=f"report-failed:{wound.id}:{datetime.now():%Y%m%d%H%M%S}")


def account_event(user, event, title, body, priority="normal", icon="shield", url=None, action=None, key=None,
                  refresh=False):
    if user is None or user.role != "patient":
        return None
    patient = user.patients.order_by(Patient.id).first()
    return add(user.id, "account", event, title, body, priority=priority, icon=icon, patient=patient, url=url,
               action=action, key=key or f"{event}:{user.id}:{datetime.now():%Y%m%d%H%M%S%f}", refresh=refresh)


def _device():
    from .settings import _browser

    try:
        return _browser(request.user_agent.string)
    except RuntimeError:
        return "a web browser"


@user_logged_in.connect
def _on_sign_in(sender, user, **extra):
    """Successful sign-in (password, Google, or straight after registering)."""
    if getattr(user, "role", None) != "patient":
        return
    try:
        path = request.path
    except RuntimeError:
        path = ""
    now = datetime.now()
    if path == "/register":
        account_event(user, "welcome", "Welcome to WoundScan AI",
                      "Your account was created. Start by adding your wound and uploading a first photo.",
                      icon="sparkles", url="/my/upload", action="Upload a photo", key=f"welcome:{user.id}")
    else:
        how = "Google" if path == "/auth/google" else "email and password"
        account_event(user, "sign_in", "New sign-in to your account",
                      f"Signed in with {how} on {_device()} at {now:%H:%M} on {now:%d %b %Y}. "
                      "If this wasn't you, change your password in Settings.",
                      icon="key", url="/my/settings#account", action="Review account")
    commit_quietly()


def failed_sign_in(user):
    """A wrong password was entered for this account. One notification per hour at most."""
    now = datetime.now()
    account_event(user, "sign_in_failed", "Unsuccessful sign-in attempt",
                  f"A wrong password was entered for your account on {_device()} at {now:%H:%M}. "
                  "If this wasn't you, consider changing your password in Settings.",
                  priority="important", icon="lock", url="/my/settings#account", action="Account security",
                  key=f"sign_in_failed:{user.id}:{now:%Y%m%d%H}", refresh=True)
    commit_quietly()


# --------------------------------------------------------------------------- Care Reminders -> notification centre
def sync_reminders(patient, prefs=None, now=None):
    """Record the Care Reminder alerts that are due right now (same rules as the in-app banner) and mark reminder
    notifications read once their activity was marked done or cancelled. Returns the number of new notifications."""
    from .reminders import KIND_ICONS, _fmt_when, alert_occurrences, find_occurrence, now_for
    from .settings import prefs_for

    user = owner_of(patient)
    if user is None:
        return 0
    try:
        prefs = prefs or prefs_for(user)
        now = now or now_for(patient)
        created, changed = 0, False
        for o in alert_occurrences(patient, prefs, now):
            st = o.state(now)
            awaiting = st == "awaiting"
            key = f"rem:{o.ident}" + (f"@{o.snoozed_until:%Y%m%d%H%M}" if o.snoozed_until else "")
            existing = Notification.query.filter_by(user_id=user.id, dedupe_key=key).first()
            if existing is not None and (existing.event == "reminder_awaiting" or not awaiting or existing.deleted_at):
                continue
            when = _fmt_when(o.on, o.time)
            wound = o.wound
            if awaiting:
                title, ev, pri = f"Please confirm: {o.title}", "reminder_awaiting", "action"
                body = (f"{o.kind_label} scheduled for {when}. If you did it, mark it done in Care Reminders; "
                        "nothing is counted as missed.")
            else:
                title, ev = f"Time for: {o.title}", "reminder_due"
                pri = "important" if st == "due" else "normal"
                body = f"{o.kind_label} · {when}. Mark it done in Care Reminders when you have finished."
            n = add(user.id, "care", ev, title, body, priority=pri, icon=KIND_ICONS.get(o.kind, "alarm"),
                    patient=patient, wound=wound, entity=("reminder", o.r.id), entity_key=o.ident,
                    url=f"/my/reminders?occ={o.ident}", action="Open reminder", key=key, refresh=existing is not None)
            created += 1 if n is not None and existing is None else 0
            changed = changed or n is not None
        # an activity marked done (or cancelled) no longer needs attention
        for n in Notification.query.filter_by(user_id=user.id, category="care", read_at=None, deleted_at=None).all():
            r = db.session.get(CareReminder, n.entity_id) if n.entity_id else None
            if r is None or r.patient_id != patient.id:
                continue
            day = (n.entity_key or "").split(":", 1)[-1]
            try:
                occ = find_occurrence(r, datetime.strptime(day, "%Y-%m-%d").date())
            except ValueError:
                occ = None
            if r.archived or r.lifecycle == "cancelled" or (occ is not None and (occ.done_at or occ.skipped)):
                n.read_at = datetime.now()
                changed = True
        if changed:  # nothing to save on most visits: no write at all
            db.session.commit()
        return created
    except Exception:  # noqa: BLE001 - the page must open even if the sync fails
        db.session.rollback()
        current_app.logger.exception("Care Reminder notifications could not be synced")
        return 0


def _patient_of_current():
    if not current_user.is_authenticated or current_user.role != "patient":
        return None
    from .family import active_patient
    return active_patient()


@bp.before_app_request
def _auto_sync():
    """Keep due Care Reminders in the notification centre while the patient uses the app (at most once a minute)."""
    if request.method != "GET" or (request.endpoint or "static") in ("static",) or not current_user.is_authenticated:
        return
    if current_user.role != "patient" or time.time() - session.get("_nsync", 0) < SYNC_EVERY:
        return
    session["_nsync"] = time.time()
    p = _patient_of_current()
    if p is not None:
        sync_reminders(p)


# --------------------------------------------------------------------------- reading
def _mine():
    return Notification.query.filter_by(user_id=current_user.id, deleted_at=None)


def counts(user_id):
    rows = db.session.query(Notification.read_at.is_(None), Notification.priority, db.func.count()) \
        .filter(Notification.user_id == user_id, Notification.deleted_at.is_(None)) \
        .group_by(Notification.read_at.is_(None), Notification.priority).all()
    out = dict(total=0, unread=0, read=0, important=0)
    for unread, pri, n in rows:
        out["total"] += n
        out["unread" if unread else "read"] += n
        if pri in ("important", "action"):
            out["important"] += n
    return out


@bp.app_context_processor
def _inject():
    def notif_unread():
        if not current_user.is_authenticated or current_user.role != "patient":
            return 0
        if g.get("_ws_nunread") is None:
            g._ws_nunread = _mine().filter(Notification.read_at.is_(None)).count()
        return g._ws_nunread

    return {"notif_unread": notif_unread}


def _tz(patient):
    from .reminders import tz_for_patient

    try:
        return ZoneInfo(tz_for_patient(patient)) if patient else None
    except Exception:  # noqa: BLE001
        return None


def _local(dt, tz):
    """Stored times are the server's local time; show them in the patient's timezone (Settings)."""
    if dt is None or tz is None:
        return dt
    return dt.astimezone(tz).replace(tzinfo=None)


def _when(dt, now):
    secs = (now - dt).total_seconds()
    if secs < 60:
        return "Just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if dt.date() == now.date():
        return f"Today, {dt:%H:%M}"
    if dt.date() == now.date() - timedelta(days=1):
        return f"Yesterday, {dt:%H:%M}"
    return f"{dt:%d %b %Y}, {dt:%H:%M}"


def _group(dt, now):
    days = (now.date() - dt.date()).days
    return "Today" if days <= 0 else "Yesterday" if days == 1 else "Earlier this week" if days < 7 else "Older"


def card(n, now, tz):
    at = _local(n.created_at, tz)
    return dict(n=n, at=at, when=_when(at, now), group=_group(at, now), iso=at.isoformat(timespec="minutes"),
                search=" ".join(filter(None, (n.title, n.body, n.category_label, n.wound_label, n.priority_label))).lower())


def render_page(patient):
    from .settings import in_quiet_hours, prefs_for

    if patient is not None:
        sync_reminders(patient)
        session["_nsync"] = time.time()
    tz = _tz(patient)
    now = _local(datetime.now(), tz)
    rows = _mine().order_by(Notification.created_at.desc(), Notification.id.desc()).limit(LIST_LIMIT).all()
    cards = [card(n, now, tz) for n in rows]
    by_cat = {k: 0 for k in NOTIFICATION_CATEGORIES}
    for n in rows:
        by_cat[n.category] = by_cat.get(n.category, 0) + 1
    prefs = prefs_for(current_user)
    kinds_off = [label for key, label in (("dressing", "dressing and cleaning"), ("medication", "medication"),
                                          ("appointment", "appointments"), ("review", "treatment reviews"),
                                          ("other", "other reminders")) if not getattr(prefs, f"remind_{key}")]
    from .reminders import now_for, tz_for_patient

    pnow = now_for(patient) if patient else datetime.now()
    delivery = dict(in_app=bool(prefs.in_app_alerts), browser=bool(prefs.browser_alerts), quiet_start=prefs.quiet_start,
                    quiet_end=prefs.quiet_end, quiet_now=in_quiet_hours(prefs, pnow), kinds_off=kinds_off,
                    snoozed_until=prefs.alerts_snoozed_until if prefs.alerts_snoozed_until and prefs.alerts_snoozed_until > pnow else None,
                    tz=tz_for_patient(patient) if patient else "")
    return render_template("portal/notifications.html", patient=patient, cards=cards, c=counts(current_user.id),
                           by_cat=by_cat, categories=NOTIFICATION_CATEGORIES, cat_icons=NOTIFICATION_CATEGORY_ICONS,
                           priorities=NOTIFICATION_PRIORITIES, delivery=delivery, now=now, limit=LIST_LIMIT)


# --------------------------------------------------------------------------- actions
def _own(nid):
    if current_user.role != "patient":
        abort(403)
    n = db.session.get(Notification, nid)
    if n is None or n.user_id != current_user.id or n.deleted_at:
        abort(404)
    return n


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json"


def _reply(msg):
    if _wants_json():
        return jsonify(ok=True, message=msg, counts=counts(current_user.id))
    flash(msg, "success")
    return redirect(url_for("portal.notifications"))


@bp.post("/<int:nid>/read")
@login_required
def mark_read(nid):
    n = _own(nid)
    n.read_at = n.read_at or datetime.now()
    db.session.commit()
    return _reply("Marked as read.")


@bp.post("/<int:nid>/unread")
@login_required
def mark_unread(nid):
    n = _own(nid)
    n.read_at = None
    db.session.commit()
    return _reply("Marked as unread.")


@bp.post("/<int:nid>/delete")
@login_required
def delete(nid):
    n = _own(nid)
    n.deleted_at = datetime.now()
    db.session.commit()
    return _reply("Notification deleted.")


@bp.post("/read-all")
@login_required
def read_all():
    if current_user.role != "patient":
        abort(403)
    n = _mine().filter(Notification.read_at.is_(None)).update({"read_at": datetime.now()}, synchronize_session=False)
    db.session.commit()
    return _reply(f"{n} notification{'s' if n != 1 else ''} marked as read." if n else "Everything was already read.")


@bp.post("/clear-read")
@login_required
def clear_read():
    if current_user.role != "patient":
        abort(403)
    if (request.form.get("confirm") or (request.get_json(silent=True) or {}).get("confirm")) != "yes":
        if _wants_json():
            return jsonify(ok=False, error="Confirm before clearing read notifications."), 400
        flash("Confirm before clearing read notifications.", "error")
        return redirect(url_for("portal.notifications"))
    n = _mine().filter(Notification.read_at.isnot(None)).update({"deleted_at": datetime.now()}, synchronize_session=False)
    db.session.commit()
    return _reply(f"{n} read notification{'s' if n != 1 else ''} cleared." if n else "There were no read notifications to clear.")


@bp.post("/<int:nid>/open")
@login_required
def open_(nid):
    """Mark the notification read and go to the record it is about (if that record still exists)."""
    n = _own(nid)
    n.read_at = n.read_at or datetime.now()
    db.session.commit()
    model = ENTITY_MODELS.get(n.entity_type or "")
    if model is not None and n.entity_id and db.session.get(model, n.entity_id) is None:
        flash("That record is no longer available. It may have been deleted.", "info")
        return redirect(url_for("portal.notifications"))
    return redirect(_safe_url(n.action_url) or url_for("portal.notifications"))


@bp.get("/api/summary")
@login_required
def api_summary():
    """Unread count for the sidebar badge (polled while WoundScan AI is open). Also records due Care Reminders."""
    if current_user.role != "patient":
        return jsonify(unread=0, total=0, latest=0)
    p = _patient_of_current()
    if p is not None and time.time() - session.get("_nsync", 0) >= 30:
        session["_nsync"] = time.time()
        sync_reminders(p)
    latest = _mine().with_entities(db.func.max(Notification.id)).scalar() or 0
    c = counts(current_user.id)
    return jsonify(unread=c["unread"], total=c["total"], latest=latest)
