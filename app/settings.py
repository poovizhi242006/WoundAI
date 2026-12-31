"""Patient Settings: appearance and comfort preferences, reminder alert preferences, privacy controls and data export.

Preferences belong to the signed-in account (users.id) and are only ever read or written for current_user.
Nothing here changes wound records, measurements, photos or reports. The reminder alert uses the existing
Care Reminders (care_reminders); there is no second reminder system and nothing is sent outside the app.
"""
import json
import os
import re
from datetime import date, datetime, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required

from . import bcrypt, db
from .models import (CHAT_LANGUAGES, JOURNAL_LANGS, PREF_DENSITY, PREF_TEXT, PREF_THEMES, REMINDER_KINDS, REMINDER_PREF_GROUP, UI_LANGUAGES,
                     CareActivity, CareReminder, ChatConversation, ChatMessage, ChatPreference, JournalEntry, JournalPhoto,
                     MedicalHistory, MedicalReport, Medication, Patient, ScaffoldTreatment, Scan, Treatment, UserPreference,
                     Wound)

bp = Blueprint("settings", __name__, url_prefix="/my/settings")

APP_NAME = "WoundScan AI"

DEFAULTS = dict(theme="light", text_size="md", density="standard", comfort=False, high_contrast=False, reduce_motion=False,
                strong_focus=False, ui_lang="en", voice_lang="en", reminder_time=None, quiet_start=None, quiet_end=None,
                in_app_alerts=True, remind_dressing=True, remind_medication=True, remind_appointment=True, remind_review=True,
                remind_other=True, alerts_snoozed_until=None, share_ai_records=True, share_journal_reports=True, demo_mode=False,
                deletion_requested_at=None, timezone=None, browser_alerts=False)
CHOICES = {"theme": PREF_THEMES, "text_size": PREF_TEXT, "density": PREF_DENSITY, "ui_lang": UI_LANGUAGES,
           "voice_lang": JOURNAL_LANGS}
BOOLS = ("comfort", "high_contrast", "reduce_motion", "strong_focus", "in_app_alerts", "remind_dressing", "remind_medication",
         "remind_appointment", "remind_review", "remind_other", "share_ai_records", "share_journal_reports", "browser_alerts", "demo_mode")
TIMES = ("reminder_time", "quiet_start", "quiet_end")
# Languages offered for the interface; only those in UI_LANGUAGES are selectable (others have no translation yet).
UI_LANGUAGE_LIST = {"en": "English", "ta": "தமிழ் · Tamil", "te": "తెలుగు · Telugu", "kn": "ಕನ್ನಡ · Kannada"}
REMIND_LABELS = {"dressing": ("Dressing changes and wound cleaning", "bandage"), "medication": ("Medication", "pill"),
                 "appointment": ("Appointments and follow-up visits", "calendar"), "review": ("Treatment reviews", "clipboard"),
                 "other": ("Photo check-ins, journal and other reminders", "alarm")}
WITHHELD_CONTEXT = {
    "records_shared": False,
    "note": ("The patient has chosen in Settings not to share their health records with the assistant. You cannot see "
             "any of their wounds, photos, measurements, journal, treatments or reports. Answer general wound-care "
             "questions only, and if they ask about their own records, explain that record sharing is switched off in "
             "Settings > Privacy & Security and that they can switch it on there."),
}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# --------------------------------------------------------------------------- reading preferences
def prefs_for(user, create=False):
    """The account's preferences (an unsaved object with the defaults if none are stored yet)."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    cache = g.get("_ws_prefs")
    if cache is not None and cache.user_id == user.id and (cache.id or not create):
        return cache
    p = UserPreference.query.filter_by(user_id=user.id).first()
    if not p:
        p = UserPreference(user_id=user.id, **DEFAULTS)
        if create:
            db.session.add(p)
    g._ws_prefs = p
    return p


def records_shared_with_ai(user):
    p = prefs_for(user)
    return True if p is None else bool(p.share_ai_records)


def demo_mode_on(patient):
    """Demo Mode (off by default): only then is the synthetic demo prescription shown in the Treatment Tracker,
    the chatbot and new medical reports. Off is real patient mode: only actual prescriptions."""
    if patient is None:
        return False
    p = UserPreference.query.filter_by(user_id=patient.doctor_id).first()
    return bool(p and p.demo_mode)


def journal_in_reports(patient):
    p = UserPreference.query.filter_by(user_id=patient.doctor_id).first()
    return True if p is None else bool(p.share_journal_reports)


def ui_state(p):
    """What the page needs to render the preferences (html attributes, JS bootstrap)."""
    cls = [c for c, on in (("comfort", p.comfort), ("hc", p.high_contrast), ("reduce-motion", p.reduce_motion),
                           ("focus-strong", p.strong_focus)) if on]
    return {"theme": p.theme, "text_size": p.text_size, "density": p.density, "classes": " ".join(cls),
            "voice_lang": p.voice_lang, "reminder_time": p.reminder_time or "", "browser_alerts": bool(p.browser_alerts),
            "timezone": p.timezone or ""}


def prefs_json(p):
    out = {k: getattr(p, k) for k in DEFAULTS}
    for k in ("alerts_snoozed_until", "deletion_requested_at"):
        out[k] = out[k].isoformat(timespec="minutes") if out[k] else None
    chat = ChatPreference.query.filter_by(user_id=p.user_id).first()
    out["chat_lang"] = chat.language if chat else "auto"
    return out


# --------------------------------------------------------------------------- reminder alerts (in-app only)
def in_quiet_hours(p, now):
    s, e = p.quiet_start, p.quiet_end
    if not s or not e or s == e:
        return False
    t = now.strftime("%H:%M")
    return s <= t < e if s < e else (t >= s or t < e)


def alert_reminders(patient, p, now=None):
    """Care Reminder activities that should show as an in-app alert right now, following the patient's alert settings.
    The schedule engine (app/reminders.py) decides what is due; there is no second reminder system."""
    from .reminders import alert_occurrences, now_for

    return alert_occurrences(patient, p, now or now_for(patient)) if patient else []


@bp.app_context_processor
def _inject():
    if not current_user.is_authenticated:
        return {"ui": None, "reminder_alert": lambda: []}
    p = prefs_for(current_user)

    def reminder_alert():
        if current_user.role != "patient" or request.endpoint in ("portal.reminders", "portal.settings"):
            return []
        cached = g.get("_ws_alert")
        if cached is None:
            from .family import active_patient
            patient = active_patient()
            cached = g._ws_alert = alert_reminders(patient, p)
        return cached

    return {"ui": ui_state(p), "reminder_alert": reminder_alert}


# --------------------------------------------------------------------------- page
def _photo_bytes(scans):
    folder = os.path.realpath(current_app.config["UPLOAD_FOLDER"])
    total = 0
    for s in scans:
        for rel in (s.image_path, s.mask_path, s.overlay_path):
            if not rel:
                continue
            path = os.path.realpath(os.path.join(folder, rel))
            if path.startswith(folder + os.sep) and os.path.isfile(path):
                total += os.path.getsize(path)
    return total


def _human(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def _browser(ua):
    ua = ua or ""
    b = next((name for key, name in (("Edg/", "Microsoft Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                     ("Chrome/", "Chrome"), ("Safari/", "Safari")) if key in ua), "Web browser")
    o = next((name for key, name in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                     ("Mac OS", "macOS"), ("Linux", "Linux")) if key in ua), "")
    return f"{b} on {o}" if o else b


def render_settings(patient):
    from . import ai

    p = prefs_for(current_user)
    wounds = list(patient.wounds) if patient else []
    scans = [s for w in wounds for s in w.scans]
    pid = patient.id if patient else -1
    counts = {
        "wounds": len(wounds), "photos": len(scans),
        "journal": JournalEntry.query.filter_by(patient_id=pid).count(),
        "treatments": Treatment.query.filter_by(patient_id=pid).count(),
        "medications": Medication.query.filter_by(patient_id=pid).count(),
        "reminders": CareReminder.query.filter_by(patient_id=pid, archived=False, done_at=None).count(),
        "reports": MedicalReport.query.filter_by(patient_id=pid).count(),
        "chats": ChatConversation.query.filter_by(user_id=current_user.id).count(),
    }
    by_kind = {k: 0 for k in REMIND_LABELS}
    for r in CareReminder.query.filter_by(patient_id=pid, archived=False, done_at=None).all():
        if r.lifecycle != "cancelled":
            by_kind[REMINDER_PREF_GROUP.get(r.kind, "other")] += 1
    from .reminders import now_for

    now = now_for(patient) if patient else datetime.now()
    snoozed = [r for r in CareReminder.query.filter_by(patient_id=pid, archived=False, done_at=None)
               .filter(CareReminder.snoozed_until > now).all()]
    google = bool(current_user.firebase_uid)
    return render_template(
        "portal/settings.html", patient=patient, prefs=p, pj=prefs_json(p), themes=PREF_THEMES, text_sizes=PREF_TEXT,
        densities=PREF_DENSITY, ui_langs=UI_LANGUAGE_LIST, ui_available=UI_LANGUAGES, chat_langs=CHAT_LANGUAGES,
        voice_langs=JOURNAL_LANGS, remind_labels=REMIND_LABELS, by_kind=by_kind, counts=counts,
        photo_size=_human(_photo_bytes(scans)), wounds=wounds, google=google, browser=_browser(request.user_agent.string),
        alerts_now=alert_reminders(patient, p, now), snoozed=snoozed, quiet_now=in_quiet_hours(p, now), now=now,
        ai_ready=ai.is_configured(), version=current_app.config.get("APP_VERSION", "1.0.0"),
        reports_count=counts["reports"])


# --------------------------------------------------------------------------- write: preferences
def _clean(field, value):
    if field in CHOICES:
        if value not in CHOICES[field]:
            raise ValueError("That option isn't available.")
        return value
    if field in BOOLS:
        if not isinstance(value, bool):
            raise ValueError("Expected on or off.")
        return value
    if field == "timezone":
        if value in (None, ""):
            return None
        from .reminders import _tz_valid

        if not isinstance(value, str) or len(value) > 64 or not _tz_valid(value):
            raise ValueError("That timezone isn't recognised.")
        return value
    if field in TIMES:
        if value in (None, ""):
            return None
        if not isinstance(value, str) or not _TIME.match(value):
            raise ValueError("Enter the time as HH:MM.")
        return value
    raise ValueError("Unknown setting.")


@bp.post("/prefs")
@login_required
def save_prefs():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify(error="Nothing to save."), 400
    p = prefs_for(current_user, create=True)
    saved = []
    try:
        for field, value in data.items():
            if field == "chat_lang":
                if value != "auto" and value not in CHAT_LANGUAGES:
                    raise ValueError("That language isn't available for the assistant.")
                cp = ChatPreference.query.filter_by(user_id=current_user.id).first()
                if not cp:
                    cp = ChatPreference(user_id=current_user.id)
                    db.session.add(cp)
                cp.language = value
            else:
                setattr(p, field, _clean(field, value))
            saved.append(field)
    except ValueError as e:
        db.session.rollback()
        return jsonify(error=str(e), field=field), 400
    p.updated_at = datetime.now()
    db.session.commit()
    return jsonify(ok=True, saved=saved, prefs=prefs_json(p), ui=ui_state(p))


@bp.post("/alerts/snooze")
@login_required
def snooze_alerts():
    p = prefs_for(current_user, create=True)
    choice = request.form.get("for") or (request.get_json(silent=True) or {}).get("for")
    now = datetime.now()
    if choice == "1h":
        p.alerts_snoozed_until, msg = now + timedelta(hours=1), "Reminder alerts snoozed for 1 hour."
    elif choice == "tomorrow":
        p.alerts_snoozed_until = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
        if p.reminder_time:
            h, m = map(int, p.reminder_time.split(":"))
            p.alerts_snoozed_until = p.alerts_snoozed_until.replace(hour=h, minute=m)
        msg = "Reminder alerts snoozed until tomorrow."
    elif choice == "clear":
        p.alerts_snoozed_until, msg = None, "Reminder alerts are back on."
    else:
        abort(400)
    db.session.commit()
    if request.is_json:
        return jsonify(ok=True, prefs=prefs_json(p))
    flash(msg, "success")
    nxt = request.form.get("next") or ""
    return redirect(nxt if nxt.startswith("/my/") and "//" not in nxt else url_for("portal.settings") + "#notifications")


# --------------------------------------------------------------------------- write: account
@bp.post("/password")
@login_required
def change_password():
    cur, new, again = (request.form.get(k, "") for k in ("current_password", "new_password", "confirm_password"))
    back = redirect(url_for("portal.settings") + "#account")
    if not bcrypt.check_password_hash(current_user.password_hash, cur):
        flash("Your current password is not correct. If you only sign in with Google, your password is managed by Google.", "error")
        return back
    if len(new) < 8:
        flash("Choose a new password with at least 8 characters.", "error")
        return back
    if new != again:
        flash("The new passwords don't match.", "error")
        return back
    if bcrypt.check_password_hash(current_user.password_hash, new):
        flash("The new password is the same as the current one.", "error")
        return back
    current_user.password_hash = bcrypt.generate_password_hash(new).decode()
    from .notifications import account_event

    account_event(current_user, "password_changed", "Your password was changed",
                  "The password for your WoundScan AI account was changed. If you didn't do this, contact support "
                  "from Help & Support.", priority="important", icon="key", url="/my/settings#account",
                  action="Account security")
    db.session.commit()
    flash("Password changed. Use the new password the next time you sign in.", "success")
    return back


@bp.post("/deletion")
@login_required
def deletion_request():
    p = prefs_for(current_user, create=True)
    if request.form.get("action") == "cancel":
        p.deletion_requested_at = None
        from .notifications import account_event

        account_event(current_user, "deletion_withdrawn", "Account deletion request withdrawn",
                      "Your request to delete your account was withdrawn. Your records stay as they are.",
                      url="/my/settings#privacy", action="Privacy settings")
        flash("Your account deletion request was withdrawn.", "success")
    else:
        if request.form.get("confirm") != "DELETE":
            flash("Type DELETE to confirm the request.", "error")
            return redirect(url_for("portal.settings") + "#privacy")
        p.deletion_requested_at = datetime.now()
        from .notifications import account_event

        account_event(current_user, "deletion_requested", "Account deletion requested",
                      "Your request to delete your account is saved. Nothing has been deleted yet, and you can "
                      "withdraw the request in Settings.", priority="important", icon="user-x",
                      url="/my/settings#privacy", action="Privacy settings")
        flash("Your deletion request is saved. Nothing has been deleted yet.", "success")
    db.session.commit()
    return redirect(url_for("portal.settings") + "#privacy")


# --------------------------------------------------------------------------- data export
_SKIP_COLS = {"password_hash", "firebase_uid", "image_path", "mask_path", "overlay_path", "pdf_path", "audio_path"}


def _row(obj):
    out = {}
    for c in obj.__table__.columns:
        if c.name in _SKIP_COLS:
            continue
        v = getattr(obj, c.name)
        out[c.name] = v.isoformat() if isinstance(v, (date, datetime)) else v
    return out


@bp.get("/export.json")
@login_required
def export_data():
    """Everything stored for the signed-in patient, as JSON. Photos and recordings are listed, not embedded."""
    if current_user.role != "patient":
        abort(403)
    patient = current_user.patients.order_by(Patient.id).first()
    out = {
        "export": {"app": APP_NAME, "created_at": datetime.now().isoformat(timespec="seconds"),
                   "note": ("Your own records as stored in WoundScan AI. Patient-reported entries are your own observations. "
                            "Photo and voice files are listed by date only; download photos from the app.")},
        "account": {"name": current_user.name, "email": current_user.email, "role": current_user.role,
                    "google_sign_in": bool(current_user.firebase_uid),
                    "created_at": current_user.created_at.isoformat() if current_user.created_at else None},
        "preferences": prefs_json(prefs_for(current_user)),
    }
    if patient:
        wids = [w.id for w in patient.wounds]
        scans = Scan.query.filter(Scan.wound_id.in_(wids)).all() if wids else []
        sids = [s.id for s in scans]
        out["patient"] = _row(patient)
        out["medical_history"] = [_row(h) for h in MedicalHistory.query.filter_by(patient_id=patient.id)]
        out["wounds"] = [_row(w) for w in patient.wounds]
        out["photos"] = [dict(_row(s), has_photo=bool(s.image_path)) for s in scans]
        out["dressing_records"] = [_row(t) for t in ScaffoldTreatment.query.filter(ScaffoldTreatment.wound_id.in_(wids))] if wids else []
        out["treatments"] = [_row(t) for t in Treatment.query.filter_by(patient_id=patient.id)]
        out["medications"] = [_row(m) for m in Medication.query.filter_by(patient_id=patient.id)]
        out["care_activity"] = [_row(a) for a in CareActivity.query.filter_by(patient_id=patient.id)]
        out["care_reminders"] = [_row(r) for r in CareReminder.query.filter_by(patient_id=patient.id)]
        out["journal_entries"] = [dict(_row(e), has_recording=bool(e.audio_path))
                                  for e in JournalEntry.query.filter_by(patient_id=patient.id)]
        out["journal_photos"] = [_row(j) for j in JournalPhoto.query.filter(JournalPhoto.scan_id.in_(sids))] if sids else []
        out["medical_reports"] = [_row(r) for r in MedicalReport.query.filter_by(patient_id=patient.id)]
    convs = ChatConversation.query.filter_by(user_id=current_user.id).all()
    out["assistant_conversations"] = [dict(_row(c), messages=[_row(m) for m in
                                           ChatMessage.query.filter_by(conversation_id=c.id).order_by(ChatMessage.id)])
                                      for c in convs]
    body = json.dumps(out, ensure_ascii=False, indent=2, default=str)
    name = f"woundscan-my-data-{date.today().isoformat()}.json"
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
