"""Patient portal: a patient logs in, uploads a wound photo each week, and follows their healing."""
import os
from datetime import date, datetime, timedelta
from functools import wraps

from flask import jsonify, send_file, Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import db
from .analysis.progress import healing_summary
from .analysis.segmentation import review_message
from .models import (ETIOLOGIES, EXUDATE_LEVELS, SYMPTOMS, CheckinDetail, MedicalHistory, MedicalReport, Medication, Patient,
                     ScaffoldTreatment, Wound)
from .family import active_patient
from .ai import is_configured as ai_is_configured
from .report_pdf import render_pdf
from .reports import (ai_progress_insights, build_snapshot, create_report, progress_insights, report_file,
                      report_filename)
from sqlalchemy.exc import SQLAlchemyError

from .tracking import (assessment_for, closure_events, compare_scans, comparison as tracking_comparison, needs_wound_check,
                       update_assessment, visual_progress)
from .scan_management import deletion_block, set_tracking
from .routes import _own_scan, _own_wound, _remove_files, checkin_photos, _parse_date, delete_photo, photo_files, read_scan_uploads, save_scan_set

bp = Blueprint("portal", __name__, url_prefix="/my")
SCAN_INTERVAL_DAYS = 7


def current_patient():
    return active_patient()


def patient_required(view):
    """Logged-in patient with a completed profile; clinicians go to the clinician app."""

    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user.role != "patient":
            return redirect(url_for("main.dashboard"))
        patient = current_patient()
        if patient is None or not patient.wounds:
            return redirect(url_for("portal.welcome"))
        return view(patient, *args, **kwargs)

    return wrapper


def _ensure_patient():
    """The signed-in patient's record, created on first use (personal details are filled in later)."""
    patient = current_patient()
    if patient is None:
        patient = Patient(doctor_id=current_user.id, mrn=f"P{current_user.id:06d}", name=current_user.name)
        db.session.add(patient)
        db.session.commit()
    return patient


def patient_home(view):
    """Logged-in patient. Unlike patient_required, works before the first wound is registered."""

    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user.role != "patient":
            return redirect(url_for("main.dashboard"))
        return view(_ensure_patient(), *args, **kwargs)

    return wrapper


def _selected_wound(patient):
    wid = request.args.get("wound", type=int)
    wounds = patient.wounds
    if wid:
        for w in wounds:
            if w.id == wid:
                return w
    active = [w for w in wounds if w.status == "active"]
    return (active or wounds)[0]


def _greeting():
    h = datetime.now().hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"


def _weekly_journey(wound, today):
    """One tile per week since the first photo: the latest scan that week, or a gap."""
    scans = wound.scans
    if not scans:
        return []
    start = scans[0].taken_at.date()
    n_weeks = max((today - start).days // 7, (scans[-1].taken_at.date() - start).days // 7) + 1
    weeks = [{"index": i + 1, "start": start + timedelta(days=7 * i), "scan": None} for i in range(n_weeks)]
    for s in scans:
        weeks[min((s.taken_at.date() - start).days // 7, n_weeks - 1)]["scan"] = s
    prev = None
    for wk in weeks:
        s = wk["scan"]
        if s:
            wk["change"] = (s.area_cm2 - prev.area_cm2) / prev.area_cm2 * 100 if _comparable(prev, s) else None
            wk["first"] = prev is None
            prev = s
        wk["current"] = wk["start"] <= today < wk["start"] + timedelta(days=7)
    return weeks[-12:]  # most recent 12 weeks


def _due(wound, today):
    if not wound.scans:
        return {"date": today, "days": 0, "overdue": False}
    due = wound.scans[-1].taken_at.date() + timedelta(days=SCAN_INTERVAL_DAYS)
    days = (due - today).days
    return {"date": due, "days": days, "overdue": days < 0}


# ------------------------------------------------------------------ onboarding


@bp.route("/welcome", methods=["GET", "POST"])
@login_required
def welcome():
    if current_user.role != "patient":
        return redirect(url_for("main.dashboard"))
    patient = _ensure_patient()  # the onboarding has now been seen: My Dashboard won't redirect here again
    if patient.wounds:  # returning patient: never ask to register the same wound again
        return redirect(url_for("portal.home"))
    if request.method == "POST":
        wound, error = _create_wound(patient, request.form)
        if error:
            flash(error, "error")
            return render_template("portal/welcome.html", etiologies=ETIOLOGIES, form=request.form,
                                   default_ppc=current_app.config["DEFAULT_PX_PER_CM"])
        db.session.commit()
        if any(f and f.filename for f in request.files.getlist("image")):
            data, error = read_scan_uploads(current_app.config["DEFAULT_PX_PER_CM"])
            if error:
                flash(f"Your profile is saved, but the photo couldn't be used: {error}", "error")
                return redirect(url_for("portal.upload"))
            scan = save_scan_set(wound, data, user_id=current_user.id)
            flash("Welcome! Here is the analysis of your first photo, your healing baseline.", "success")
            return redirect(url_for("portal.scan", scan_id=scan.id))
        flash("Your profile is ready. Upload your first wound photo to set your baseline.", "success")
        return redirect(url_for("portal.upload"))
    return render_template("portal/welcome.html", etiologies=ETIOLOGIES, form={},
                           default_ppc=current_app.config["DEFAULT_PX_PER_CM"])


# ------------------------------------------------------------------ dashboard


def _comparable(a, b):
    """Two check-ins can be compared as percentages only if both have a validated outline and a confirmed scale."""
    return bool(a and b and a.measured and b.measured)


def _overview(patient):
    wounds = patient.wounds
    mains = [s for w in wounds for s in w.scans]
    return dict(
        wounds=len(wounds),
        active=sum(1 for w in wounds if w.status == "active"),
        images=sum(len(w.all_scans) for w in wounds),  # every photo, including extra views of a check-in
        analysed=sum(1 for s in mains if (s.area_cm2 or 0) > 0),
        ai_reviews=sum(1 for s in mains if s.ai_analysis),
    )


def _history(scans):
    """Date-wise measurements; change is shown only between comparable check-ins."""
    rows, prev = [], None
    for i, s in enumerate(scans):
        change = None
        if prev is not None and _comparable(prev, s):
            change = (s.area_cm2 - prev.area_cm2) / prev.area_cm2 * 100
        rows.append(dict(scan=s, week=i + 1, change=change))
        prev = s
    return list(reversed(rows))


def _treatment_overview(wound):
    tx = sorted(wound.treatments, key=lambda t: (t.applied_on, t.id))
    if not tx:
        return None
    apps = [t for t in tx if t.event in ("application", "reapplication")]
    products = [t.product for t in tx if t.product]
    return dict(
        product=products[-1] if products else None,
        first_applied=apps[0].applied_on if apps else None,
        changes=sum(1 for t in tx if t.event == "reapplication"),
        removals=sum(1 for t in tx if t.event == "removal"),
        latest=tx[-1],
        total=len(tx),
    )


def _activity(patient, limit=6):
    """Recorded events only: wound registration, photo uploads, AI reviews and treatment entries."""
    ev = []
    for w in patient.wounds:
        if w.created_at:
            ev.append((w.created_at, "bandage", "Wound registered", w.label, url_for("portal.home", wound=w.id)))
        for s in w.scans:
            views = len(s.views) if hasattr(s, "views") else 0
            extra = f" · {views + 1} photos" if views else ""
            ev.append((s.created_at or s.taken_at, "camera", "Photo uploaded", f"{w.label} · taken {s.taken_at:%d %b %Y}{extra}",
                       url_for("portal.scan", scan_id=s.id)))
            if s.ai_analysis and s.ai_analyzed_at:
                ev.append((s.ai_analyzed_at, "sparkles", "AI review completed", w.label, url_for("portal.scan", scan_id=s.id)))
        for t in w.treatments:
            when = t.created_at or datetime.combine(t.applied_on, datetime.min.time())
            ev.append((when, "pill", f"Treatment logged: {t.event}", f"{w.label} · {t.applied_on:%d %b %Y}",
                       url_for("portal.treatments", wound=w.id)))
    ev.sort(key=lambda e: e[0], reverse=True)
    return [dict(when=e[0], icon=e[1], title=e[2], text=e[3], href=e[4]) for e in ev[:limit]]


_QUALITY_CACHE = {}


def _photo_quality(scan):
    """Smart Photo Quality Check result for a stored photo (cached; the image never changes)."""
    import os

    import cv2

    from .analysis.quality import assess

    key = (scan.id, scan.image_path)
    if key not in _QUALITY_CACHE:
        try:
            bgr = cv2.imread(os.path.join(current_app.config["UPLOAD_FOLDER"], scan.image_path), cv2.IMREAD_COLOR)
            _QUALITY_CACHE[key] = assess(bgr) if bgr is not None else None
        except Exception:  # noqa: BLE001 - show "not available" rather than break the dashboard
            _QUALITY_CACHE[key] = None
    return _QUALITY_CACHE[key]


def _progress_context(wound, today):
    """Validated progress data for one wound, shared by My Dashboard and Healing Progress."""
    summary = healing_summary(wound.scans, wound.treatments)
    scans = wound.scans
    latest = scans[-1] if scans else None
    baseline = scans[0] if scans else None
    prev = scans[-2] if len(scans) > 1 else None
    comparable = len(scans) > 1 and _comparable(baseline, latest)
    by_id = {x.id: x for x in scans}
    for pt in summary.get("series", []):  # chart tooltips show a reduction % only for comparable points
        sc = by_id.get(pt["scan_id"])
        pt["cmp"] = sc is baseline or _comparable(baseline, sc)
    return dict(
        summary=summary,
        latest=latest,
        baseline=baseline,
        comparable=comparable,
        comparable_last=_comparable(prev, latest),
        closure=max(0.0, min(100.0, summary.get("par", 0.0))) if comparable else None,
        history=_history(scans),
        photo_pair=(baseline, latest) if len(scans) > 1 else None,
        weeks=_weekly_journey(wound, today),
        visual=visual_progress(wound),  # appearance over time from the stored analyses; no ruler needed
    )


@bp.route("/")
@login_required
def home():
    if current_user.role != "patient":
        return redirect(url_for("main.dashboard"))
    patient = current_patient()
    if patient is None:  # first-time patient: show the onboarding once (opening it creates the record)
        return redirect(url_for("portal.welcome"))
    today = date.today()
    common = dict(patient=patient, overview=_overview(patient), activity=_activity(patient),
                  greeting=_greeting(), today=today)
    if not patient.wounds:  # registered patient without a wound yet: an overview, not the setup form
        return render_template("portal/home.html", wound=None, latest=None, **common)
    wound = _selected_wound(patient)
    ctx = _progress_context(wound, today)
    latest = ctx["latest"]
    ai = latest.ai if latest else None
    concern = bool(
        (ai and ai.get("see_doctor_now"))
        or (ctx["comparable_last"] and ctx["summary"].get("trend") == "deteriorating")
        or (ai and str(ai.get("infection_risk", "")).lower() == "high")
    )
    apps = [t for t in wound.treatments if t.event in ("application", "reapplication")]
    return render_template(
        "portal/home.html",
        wound=wound,
        scaffold_day=(today - apps[0].applied_on).days + 1 if apps and apps[0].applied_on <= today else None,
        onset_days=(today - wound.onset_date).days if wound.onset_date else None,
        treatment=_treatment_overview(wound),
        quality=_photo_quality(latest) if latest else None,
        due=_due(wound, today),
        ai=ai,
        concern=concern,
        **ctx,
        **common,
    )


# ------------------------------------------------------------------ upload & results


def _create_wound(patient, form):
    """Register a wound from the 'Your wound' fields. Returns (wound, error)."""
    location = (form.get("location") or "").strip()
    if not location:
        return None, "Tell us where the wound is, e.g. 'Right heel'."
    wound = Wound(patient_id=patient.id, label=f"{location} wound", location=location,
                  etiology=form.get("etiology") or None, onset_date=_parse_date(form.get("onset_date")))
    db.session.add(wound)
    db.session.flush()
    scaffold_start = _parse_date(form.get("scaffold_start"))
    if scaffold_start:
        db.session.add(ScaffoldTreatment(wound_id=wound.id, applied_on=scaffold_start, event="application",
                                         product="Collagen–alginate scaffold", created_by=current_user.id))
    return wound, None


def _yes_no(value):
    return True if value == "yes" else False if value == "no" else None  # blank = not reported


def _save_checkin_detail(scan, form, bgr):
    """Store the patient's symptoms (only what they answered) and the image-quality check for a check-in."""
    import json

    from .analysis.quality import assess

    try:
        pain = int(form.get("pain_score")) if (form.get("pain_score") or "").strip() != "" else None
        pain = pain if pain is not None and 0 <= pain <= 10 else None
    except ValueError:
        pain = None
    try:
        quality = json.dumps(assess(bgr))
    except Exception:  # noqa: BLE001 - a failed quality check must never lose the upload
        current_app.logger.exception("Quality check failed for scan %s", scan.id)
        quality = None
    detail = CheckinDetail(scan_id=scan.id, pain_score=pain, other_symptoms=(form.get("other_symptoms") or "").strip()[:300] or None,
                           quality_json=quality, **{k: _yes_no(form.get(f"sym_{k}")) for k, _ in SYMPTOMS})
    db.session.add(detail)
    db.session.commit()
    return detail


@bp.route("/upload", methods=["GET", "POST"])
@patient_home
def upload(patient):
    """The four-step check-in. A patient without a wound registers it here together with the first photo."""
    wound = _selected_wound(patient) if patient.wounds else None
    # Each photo needs its own confirmed scale: the previous photo's px/cm says nothing about this camera distance.
    default_ppc = current_app.config["DEFAULT_PX_PER_CM"]
    if request.method == "POST":
        data, error = read_scan_uploads(default_ppc)
        if not error and wound is None:
            wound, error = _create_wound(patient, request.form)
        if error:
            db.session.rollback()
            flash(error, "error")
            return redirect(request.url)
        scan = save_scan_set(wound, data, user_id=current_user.id)
        _save_checkin_detail(scan, request.form, data[0]["bgr"])
        from . import notifications

        notifications.scan_uploaded(scan)
        notifications.commit_quietly()
        jid = request.form.get("journal_entry", type=int)
        if jid:  # opened from a Daily Wound Journal entry: link this photo to it (no copy is made)
            from .journal import attach_uploaded_photo

            entry = attach_uploaded_photo(patient, scan, jid)
            if entry is not None and scan.area_cm2 != 0:
                flash("Photo saved and attached to your journal entry. Its analysis is on the photo's own page.", "success")
                return redirect(url_for("journal.edit", eid=entry.id))
        if not scan.area_cm2:  # failed detection: no area is stored (older rows hold 0)
            why = review_message(scan.method)
            flash((f"No measurement was taken: {why} " if why else "We couldn't find the wound in that photo. ")
                  + "Draw a box around the wound on this photo below, or upload a new one.", "error")
        return redirect(url_for("portal.scan", scan_id=scan.id))
    return render_template(
        "portal/upload.html",
        patient=patient,
        wound=wound,
        etiologies=ETIOLOGIES,
        default_ppc=default_ppc,
        has_calibration=False,
        sticker_cm=current_app.config.get("REFERENCE_STICKER_CM", 2.0),
        now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        symptoms=SYMPTOMS,
    )


@bp.route("/scans/<int:scan_id>")
@patient_required
def scan(patient, scan_id):
    s = _own_scan(scan_id)
    if s.parent_id:
        return redirect(url_for("portal.scan", scan_id=s.parent_id))
    scans = s.wound.scans
    idx = scans.index(s)
    week = (s.taken_at.date() - scans[0].taken_at.date()).days // 7 + 1
    return render_template(
        "portal/scan.html",
        patient=patient,
        wound=s.wound,
        scan=s,
        prev=scans[idx - 1] if idx > 0 else None,
        baseline=scans[0],
        week=week,
        number=idx + 1,
        checkin=checkin_photos(s),
        tracking=assessment_for(s),
        compare=tracking_comparison(s),
        wound_check=needs_wound_check(s),
        other_wounds=[w for w in patient.wounds if w.id != s.wound_id],
        etiologies=ETIOLOGIES,
        now_local=datetime.now().strftime("%Y-%m-%dT%H:%M"),
    )


@bp.route("/scans/<int:scan_id>/date", methods=["POST"])
@patient_home
def scan_date(patient, scan_id):
    """Correct when a photo was taken. Only the date moves (and with it the photo's place in the history);
    its measurements and analysis are not recalculated or changed."""
    s = _own_scan(scan_id)
    main = s.parent or s
    try:
        taken = datetime.strptime(request.form.get("taken_at", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        flash("Enter the date and time the photo was taken.", "error")
        return redirect(url_for("portal.scan", scan_id=main.id))
    if taken > datetime.now() + timedelta(minutes=5):
        flash("The date a photo was taken can't be in the future.", "error")
        return redirect(url_for("portal.scan", scan_id=main.id))
    for x in [main, *main.views]:
        x.taken_at = taken
    db.session.commit()
    # The order of check-ins decides which earlier photo each one is compared with: refresh the derived
    # tracking state of this wound's check-ins. Stored analysis results (outline, area, confidence,
    # corrections, history) are not touched, and a clinician's closure decision is never overwritten.
    for x in main.wound.scans:
        try:
            update_assessment(x)
        except Exception:  # noqa: BLE001 - a date fix must not fail because one old photo can't be re-assessed
            db.session.rollback()
            current_app.logger.exception("Could not refresh tracking for scan %s", x.id)
    flash(f"Photo date changed to {taken:%d %b %Y, %H:%M}. Its measurements are unchanged.", "success")
    return redirect(url_for("portal.scan", scan_id=main.id))


@bp.route("/scans/<int:scan_id>/delete", methods=["POST"])
@patient_home
def scan_delete(patient, scan_id):
    """Delete one of the patient's own photographs (after the confirmation dialog). The wound is kept."""
    s = _own_scan(scan_id)  # 404 for anyone else's photo
    wid = s.wound_id
    back = _safe_next(request.form.get("next")) or url_for("portal.wound_detail", wound_id=wid)
    blocked = deletion_block(s)  # clinical record retention, enforced here whatever the page showed
    if blocked:
        if _wants_json():
            return jsonify(ok=False, restricted=True, error=blocked,
                           hint="You can exclude it from healing tracking instead."), 409
        flash(blocked + " You can exclude it from healing tracking instead.", "error")
        return redirect(back)
    try:
        delete_photo(s)
    except SQLAlchemyError:
        current_app.logger.exception("Photo %s could not be deleted", scan_id)
        if _wants_json():
            return jsonify(ok=False, error="We couldn't delete that photograph. Nothing was changed."), 500
        flash("We couldn't delete that photograph. Nothing was changed. Please try again.", "error")
    else:
        if _wants_json():
            return jsonify(ok=True, message="Photograph deleted.")
        flash("Photograph deleted. Your measurements and healing graph now use the remaining photos.", "success")
    return redirect(back)


def _wants_json():
    return request.accept_mimetypes.best == "application/json" or request.headers.get("X-Requested-With") == "fetch"


def _safe_next(url):
    """Only same-site paths are accepted as a return address."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else None


@bp.route("/scans/<int:scan_id>/wound-check", methods=["POST"])
@patient_home
def scan_wound_check(patient, scan_id):
    """The patient's answer to "Is this your <wound>?" for a photo the app could not match by itself.

    'same' keeps the photo where it is and stops asking. 'move' puts it under another of the patient's own
    wounds, or under a new wound registered here; nothing is copied or deleted.
    """
    from .tracking import confirm_wound, move_to_wound

    s = _own_scan(scan_id)  # 404 for anyone else's photo
    action = request.form.get("action")
    if action == "same":
        confirm_wound(s)
        flash(f"Thank you. This photo stays with your {s.wound.label.lower()}.", "success")
        return redirect(url_for("portal.scan", scan_id=s.id))
    if action != "move":
        abort(400)
    target_id = request.form.get("target") or ""
    if target_id == "new":
        target, error = _create_wound(patient, request.form)
        if error:
            db.session.rollback()
            flash(error, "error")
            return redirect(url_for("portal.scan", scan_id=s.id) + "#woundCheck")
        db.session.commit()
    else:
        target = db.session.get(Wound, int(target_id)) if target_id.isdigit() else None
        if target is None or target.patient_id != patient.id:
            abort(404)
    error = move_to_wound(s, target, current_user.id)
    if error:
        flash(error, "error")
        return redirect(url_for("portal.scan", scan_id=s.id) + "#woundCheck")
    flash(f"Photo moved to your {target.label.lower()}. Both wounds' progress has been updated.", "success")
    return redirect(url_for("portal.scan", scan_id=s.id))


@bp.route("/scans/<int:scan_id>/tracking", methods=["POST"])
@patient_home
def scan_tracking(patient, scan_id):
    """Exclude one of the patient's own photos from healing tracking, or restore it.

    Only the tracking flag (and its audit row) changes: the photo, dates, measurement and AI analysis are
    untouched. Returns the recalculated graph data and summary so the page refreshes without a reload.
    """
    s = _own_scan(scan_id)  # 404 for anyone else's photo
    action = request.form.get("action") or (request.get_json(silent=True) or {}).get("action")
    changed, error = set_tracking(s, action, current_user.id)
    if error:
        return jsonify(ok=False, error=error), 400
    if changed:
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Tracking flag of photo %s could not be saved", scan_id)
            return jsonify(ok=False, error="We couldn't save that change. Nothing was changed. Please try again."), 500
    w = s.wound
    db.session.refresh(w)
    mp = _measured_progress(w)
    return jsonify(
        ok=True, changed=changed, scan_id=s.id, excluded=bool(s.excluded_from_tracking),
        message=("Photo excluded from healing tracking. It stays in your photo history." if s.excluded_from_tracking
                 else "Photo restored to healing tracking.") if changed else
                ("This photo is already excluded from healing tracking." if s.excluded_from_tracking
                 else "This photo is already included in healing tracking."),
        chart=_chart_data(w, mp["valid"]),
        summary=dict(
            valid=len(mp["valid"]),
            initial=mp["valid"][0].area_cm2 if mp["valid"] else None,
            latest=mp["last_v"].area_cm2 if mp["last_v"] else None,
            change_cm2=mp["delta"]["cm2"] if mp["delta"] else None,
            change_pct=mp["delta"]["pct"] if mp["delta"] else None,
        ),
    )


# ------------------------------------------------------------------ timeline & profile


@bp.route("/timeline")
@patient_home
def timeline(patient):
    """Healing Progress: measurement history, trend, photo comparison and past analyses for one wound."""
    if not patient.wounds:
        return render_template("portal/timeline.html", patient=patient, wound=None, latest=None)
    wound = _selected_wound(patient)
    ctx = _progress_context(wound, date.today())
    reviews = [x for x in reversed(wound.scans) if x.ai]
    scans = wound.scans
    mp = _measured_progress(wound)
    tracked = [x for x in scans if not x.excluded_from_tracking]
    pick_a, pick_b, preset = _compare_pick(scans)
    return render_template(
        "portal/timeline.html",
        patient=patient,
        wound=wound,
        pair=compare_scans(pick_a, pick_b) if pick_a and pick_b else None,
        pick_a=pick_a,
        pick_b=pick_b,
        preset=preset,
        latest_progress=compare_scans(tracked[-2], tracked[-1]) if len(tracked) > 1 else None,
        rows=_timeline_rows(scans),
        numbers={x.id: i + 1 for i, x in enumerate(scans)},
        delete_blocks={x.id: deletion_block(x) for x in scans},
        date_issues=[s for s in scans if s.date_issue],
        reviews=reviews,
        exudate_levels=EXUDATE_LEVELS,
        today=date.today().isoformat(),
        events=_wound_events(wound),
        chart=_chart_data(wound, mp["valid"]),
        insights=progress_insights(patient, wound) if scans else None,
        ai_ready=ai_is_configured(),
        monitor_days=(scans[-1].taken_at.date() - scans[0].taken_at.date()).days if scans else None,
        images=len(wound.all_scans),
        **mp,
        **ctx,
    )


def _compare_pick(scans):
    """The two check-ins to compare, from ?a=&b= (ids of this wound's own photos only), else a preset.

    Ids that are not photos of the selected wound (another wound, another patient, deleted) are ignored,
    so nothing outside the patient's own records can be selected. Returns (older, newer, preset).
    """
    if len(scans) < 2:
        return None, None, None
    by_id = {s.id: s for s in scans}
    a, b = by_id.get(request.args.get("a", type=int)), by_id.get(request.args.get("b", type=int))
    if a and b and a.id != b.id:
        older, newer = sorted((a, b), key=lambda s: (s.taken_at, s.id))
        base = [s for s in scans if not s.excluded_from_tracking]
        base = base if len(base) >= 2 else scans
        preset = ("previous" if (older, newer) == (base[-2], base[-1])
                  else "initial" if (older, newer) == (base[0], base[-1]) else "custom")
        return older, newer, preset
    # Quick presets are automatic comparisons, so they use photos still in healing tracking when possible.
    base = [s for s in scans if not s.excluded_from_tracking]
    base = base if len(base) >= 2 else scans
    if request.args.get("cmp") == "initial":
        return base[0], base[-1], "initial"
    return base[-2], base[-1], "previous"


def _timeline_rows(scans):
    """One row per check-in, oldest first: number, dates, outline/measurement status and what changed
    compared with the check-in before it (from compare_scans, so the wording matches everywhere)."""
    rows, ref = [], None
    for i, s in enumerate(scans):
        # A photo excluded from tracking is not compared, and is skipped as the "scan before" of later ones.
        cmp_ = compare_scans(ref[1], s) if ref and not s.excluded_from_tracking else None
        rows.append(dict(scan=s, number=i + 1, compare=cmp_, ref_number=ref[0] if cmp_ else None,
                         ref_id=ref[1].id if cmp_ else None,
                         observations=[m for m in cmp_["messages"]] if cmp_ else []))
        if not s.excluded_from_tracking:
            ref = (i + 1, s)
    return rows


def _gap_reason(s):
    if s.excluded_from_tracking:
        return "Excluded from healing tracking by you (not plotted, not counted as 0 cm²)"
    a = s.assessment
    if a and a.state == "possible-closure" and a.closure_status != "not-confirmed":
        return "Possible closure (not plotted as 0 cm²)"
    if review_message(s.method) or not (s.area_cm2 or 0) > 0:
        return "No validated wound outline"
    return "No confirmed ruler or sticker scale"


def _chart_data(w, valid):
    """Everything the Healing Progress graph draws, straight from stored records.

    Only valid (ruler-calibrated, accepted-outline) measurements become points, ordered by the date the photo
    was taken (ties broken by record id). Dates are sent as plain local date-times without a timezone, and the
    chart reads them as such, so nothing shifts by a day across timezones.
    """
    points, first, prev = [], None, None
    for s in valid:
        pt = dict(
            id=s.id, t=s.taken_at.strftime("%Y-%m-%dT%H:%M"), area=round(s.area_cm2, 3),
            length=round(s.length_cm, 2) if s.length_cm else None, width=round(s.width_cm, 2) if s.width_cm else None,
            perimeter=round(s.perimeter_cm, 2) if s.perimeter_cm else None,
            conf=round(s.confidence, 2) if s.confidence is not None else None,
            notes=(s.notes or "")[:140] or None, ai=bool(s.ai_analysis),
            thumb=url_for("main.scan_file", scan_id=s.id, kind="crop"), href=url_for("portal.scan", scan_id=s.id),
            prev=round(s.area_cm2 - prev.area_cm2, 3) if prev else None,
            prev_pct=round((s.area_cm2 - prev.area_cm2) / prev.area_cm2 * 100, 1) if prev else None,
            first=round(s.area_cm2 - first.area_cm2, 3) if first else None,
            first_pct=round((s.area_cm2 - first.area_cm2) / first.area_cm2 * 100, 1) if first else None,
        )
        points.append(pt)
        first = first or s
        prev = s
    markers = [dict(t=t.applied_on.strftime("%Y-%m-%dT00:00"), event=t.event, product=t.product) for t in w.treatments]
    # Possible / confirmed closures are separate events, never a 0 cm² point. Not-confirmed ones are left out.
    closures = [dict(id=e["scan"].id, t=e["scan"].taken_at.strftime("%Y-%m-%dT%H:%M"), confirmed=e["confirmed"],
                     href=url_for("portal.scan", scan_id=e["scan"].id))
                for e in closure_events(w) if not e["rejected"]]
    # Check-ins without a valid measurement are shown as gaps on the date axis, never as values.
    valid_ids = {s.id for s in valid}
    gaps = [dict(id=s.id, t=s.taken_at.strftime("%Y-%m-%dT%H:%M"), reason=_gap_reason(s),
                 href=url_for("portal.scan", scan_id=s.id))
            for s in w.scans if s.id not in valid_ids]
    hidden = sum(1 for s in w.scans if s.excluded_from_tracking)
    return dict(points=points, markers=markers, closures=closures, gaps=gaps, today=date.today().isoformat(),
                excluded=len(w.scans) - len(valid) - hidden, hidden=hidden, total=len(w.scans))


@bp.route("/timeline/insights", methods=["POST"])
@patient_home
def timeline_insights(patient):
    """AI-written version of the progress insights (de-identified facts only). Returns JSON."""
    from .ai import AIError

    w = _own_wound(request.form.get("wound_id", type=int) or 0)
    if not ai_is_configured():
        return jsonify(error="AI is not configured on this server."), 400
    if not w.scans:
        return jsonify(error="Upload a photo first."), 400
    try:
        paras, model = ai_progress_insights(w, build_snapshot(patient, w))
    except AIError as exc:
        return jsonify(error=str(exc)), 502
    return jsonify(paragraphs=paras, model=model)


def _measured_progress(w):
    """Graph and initial-vs-latest from ruler-calibrated measurements only, in date order.

    Photos without a valid measurement are left out of the graph (never plotted as 0, never interpolated).
    """
    valid = _valid_measurements(w.scans)
    trend = healing_summary(valid, w.treatments) if len(valid) >= 2 else None
    first_v, last_v = (valid[0], valid[-1]) if len(valid) >= 2 else (None, None)
    delta = None
    if first_v:
        diff = last_v.area_cm2 - first_v.area_cm2
        delta = dict(cm2=diff, pct=diff / first_v.area_cm2 * 100,
                     days=(last_v.taken_at.date() - first_v.taken_at.date()).days)
    return dict(valid=valid, trend=trend, first_v=first_v, last_v=last_v, delta=delta)


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """Personal details. Available before wound setup is finished."""
    if current_user.role != "patient":
        return redirect(url_for("main.dashboard"))
    patient = current_patient()
    if patient is None:
        patient = Patient(doctor_id=current_user.id, mrn=f"P{current_user.id:06d}", name=current_user.name)
        db.session.add(patient)
        db.session.commit()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "profile":
            patient.name = request.form.get("name", "").strip()[:120] or patient.name
            if patient.relation:   # a family member: the account holder's own name stays as it is
                from .family import clean_relation
                rel, rel_err = clean_relation(request.form.get("relation"), request.form.get("relation_other"))
                if rel:
                    patient.relation = rel
                elif request.form.get("relation"):
                    flash(rel_err + " The relationship was not changed.", "error")
                age = request.form.get("age", type=int)
                if age is not None and 0 <= age <= 120 and age != patient.age:
                    patient.age_years, patient.age_on = age, date.today()
            else:
                current_user.name = patient.name
            patient.dob = _parse_date(request.form.get("dob"))
            patient.sex = request.form.get("sex") or None
            patient.diabetic = bool(request.form.get("diabetic"))
            db.session.commit()
            flash("Profile updated.", "success")
        elif action == "wound":
            from .family import _owned, add_person, read_person, set_active
            location = request.form.get("location", "").strip()
            person = request.form.get("person") or ""
            owner_p = patient
            if person == "new":
                values, err = read_person(request.form)
            else:
                values, err = None, None
                if person:
                    owner_p = _owned(int(person) if person.isdigit() else None, current_user)
                    if owner_p is None:
                        abort(404)
            if not location:
                flash("Enter where the wound is.", "error")
            elif err:
                flash(err, "error")
                if request.form.get("return_to") == "wounds":
                    return redirect(url_for("portal.wounds"))
            else:
                if values:
                    owner_p = add_person(current_user, values)
                set_active(owner_p)
                w = Wound(patient_id=owner_p.id, label=f"{location} wound", location=location,
                          etiology=request.form.get("etiology") or None,
                          onset_date=_parse_date(request.form.get("onset_date")))
                db.session.add(w)
                db.session.commit()
                flash(("Wound added for " + owner_p.name + ". " if owner_p.relation else "Wound added. ")
                      + "Upload its first photo to start tracking.", "success")
                return redirect(url_for("portal.upload", wound=w.id))
        else:
            abort(400)
        return redirect(url_for("portal.profile"))
    return render_template("portal/profile.html", patient=patient,
                           wound=_selected_wound(patient) if patient.wounds else None, etiologies=ETIOLOGIES)


# ------------------------------------------------------------------ sidebar sections


def patient_portal(view):
    """Logged-in patient; the patient record may still be missing or have no wounds yet."""

    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user.role != "patient":
            return redirect(url_for("main.dashboard"))
        return view(current_patient(), *args, **kwargs)

    return wrapper


def _valid_measurements(scans):
    """Check-ins whose area can be trusted: a ruler line was drawn (calibrated) and the wound was found."""
    return [s for s in scans if s.measured]


def _last_updated(w):
    """Most recent recorded change to a wound: registration, any photo, or any treatment entry."""
    stamps = [w.created_at] + [s.created_at or s.taken_at for s in w.all_scans] + [t.created_at for t in w.treatments]
    return max((x for x in stamps if x), default=None)


@bp.route("/wounds")
@patient_portal
def wounds(patient):
    """My Wounds: every wound of the signed-in patient (records come only from patient.wounds)."""
    rows = []
    for w in (patient.wounds if patient else []):
        scans = w.scans
        valid = _valid_measurements(scans)
        rows.append(dict(wound=w, checkins=len(scans), images=len(w.all_scans), latest=scans[-1] if scans else None,
                         latest_valid=valid[-1] if valid else None, updated=_last_updated(w), treatments=len(w.treatments)))
    stats = dict(total=len(rows), active=sum(1 for r in rows if r["wound"].status == "active"),
                 closed=sum(1 for r in rows if r["wound"].status == "healed"), images=sum(r["images"] for r in rows))
    # the other people on this account, so their saved wounds are always visible from here too
    from .family import people
    others = [dict(person=p, wounds=[dict(wound=w, photos=len(w.all_scans), latest=(w.scans[-1] if w.scans else None))
                                     for w in p.wounds])
              for p in people() if patient is None or p.id != patient.id]
    return render_template("portal/wounds.html", patient=patient, rows=rows, stats=stats, etiologies=ETIOLOGIES,
                           others=others)


def _wound_events(w):
    """Recorded events for one wound, newest first. Nothing is inferred: each entry is a stored record."""
    ev = []
    if w.created_at:
        ev.append((w.created_at, "bandage", "Wound registered",
                   " · ".join(x for x in (w.location, w.etiology) if x) or w.label, None))
    for i, s in enumerate(w.scans):
        n = 1 + len(s.views)
        ev.append((s.created_at or s.taken_at, "camera", "Baseline photo uploaded" if i == 0 else "New photo uploaded",
                   f"Taken {s.taken_at:%d %b %Y, %H:%M}" + (f" · {n} views" if n > 1 else ""), url_for("portal.scan", scan_id=s.id)))
        if s.calibrated and (s.area_cm2 or 0) > 0:
            ev.append(((s.created_at or s.taken_at) + timedelta(seconds=1), "ruler", "Measurement recorded",
                       f"{s.area_cm2:.2f} cm² · {s.length_cm or 0:.1f} × {s.width_cm or 0:.1f} cm (ruler-calibrated)",
                       url_for("portal.scan", scan_id=s.id)))
        if s.ai_analysis and s.ai_analyzed_at:
            ev.append((s.ai_analyzed_at, "sparkles", "AI review completed", f"Photo of {s.taken_at:%d %b %Y}",
                       url_for("portal.scan", scan_id=s.id)))
        a = s.assessment
        if a and a.manual and a.corrected_at:
            ev.append((a.corrected_at, "crosshair", "Analysis manually corrected", f"{a.source_label} · photo of {s.taken_at:%d %b %Y}",
                       url_for("portal.scan", scan_id=s.id)))
        if a and a.state == "possible-closure":
            ev.append(((s.created_at or s.taken_at) + timedelta(seconds=3), "eye", "Possible wound closure detected",
                       "AI suggestion from the photo analysis; requires clinical confirmation", url_for("portal.scan", scan_id=s.id)))
        if a and a.closure_status in ("confirmed", "not-confirmed") and a.closure_reviewed_at:
            ev.append((a.closure_reviewed_at, "check-circle" if a.closure_status == "confirmed" else "alert",
                       "Wound closure confirmed by a clinician" if a.closure_status == "confirmed" else "Clinician did not confirm closure",
                       f"Reviewed by {a.closure_reviewer_name or 'a clinician'} · photo of {s.taken_at:%d %b %Y}",
                       url_for("portal.scan", scan_id=s.id)))
        d = s.detail
        if d and d.has_symptoms:
            bits = ([f"Pain {d.pain_score}/10"] if d.pain_score is not None else []) + \
                   [label for label, val in d.reported if val] + ([d.other_symptoms] if d.other_symptoms else [])
            ev.append(((s.created_at or s.taken_at) + timedelta(seconds=2), "heart-pulse", "Symptoms reported",
                       " · ".join(bits) or "No symptoms", url_for("portal.scan", scan_id=s.id)))
    for t in w.treatments:
        when = t.created_at or datetime.combine(t.applied_on, datetime.min.time())
        ev.append((when, "pill", f"Treatment recorded: {t.event}", f"{t.product or 'Dressing'} · {t.applied_on:%d %b %Y}",
                   url_for("portal.treatments", wound=w.id)))
    for r in w.reports:
        ev.append((r.created_at, "report", f"Medical report generated (version {r.version})", r.report_no,
                   url_for("portal.report_view", report_id=r.id)))
    ev.sort(key=lambda e: e[0], reverse=True)
    return [dict(when=e[0], icon=e[1], title=e[2], text=e[3], href=e[4]) for e in ev]


@bp.route("/wounds/<int:wound_id>")
@patient_home
def wound_detail(patient, wound_id):
    """One wound's complete record. _own_wound returns 404 for any wound the signed-in patient does not own."""
    w = _own_wound(wound_id)
    scans = w.scans
    # Trend and initial-vs-latest use ruler-calibrated measurements only (never estimates, never filled gaps).
    mp = _measured_progress(w)
    photos = sorted(w.all_scans, key=lambda s: (s.taken_at, s.id))
    return render_template(
        "portal/wound_detail.html",
        patient=patient,
        wound=w,
        scans=scans,
        baseline=scans[0] if scans else None,
        latest=scans[-1] if scans else None,
        **mp,
        photos=photos,
        events=_wound_events(w),
        treatment=_treatment_overview(w),
        updated=_last_updated(w),
    )


@bp.route("/wounds/<int:wound_id>/status", methods=["POST"])
@patient_home
def wound_status(patient, wound_id):
    """Close or reopen a wound record. Nothing is deleted: photos, measurements and treatments are kept."""
    w = _own_wound(wound_id)
    target = request.form.get("status")
    if target not in ("active", "healed"):  # the two statuses the data model already supports
        abort(400)
    w.status = target
    db.session.commit()
    flash("Wound record closed. Its history is kept." if target == "healed" else "Wound record reopened.", "success")
    return redirect(url_for("portal.wound_detail", wound_id=w.id))


@bp.route("/wounds/<int:wound_id>/delete", methods=["POST"])
@patient_home
def wound_delete(patient, wound_id):
    """Delete one of the patient's own wound records, after the confirmation dialog.

    Removes the wound with all its photos, their analysis and its treatment entries (the existing
    cascades on Wound), then the photo files. Other wounds are untouched. Database first, files after:
    on a database error nothing changes.
    """
    w = _own_wound(wound_id)  # 404 for anyone else's wound
    label, files = w.label, [f for s in w.all_scans for f in photo_files(s)] + [r.pdf_path for r in w.reports if r.pdf_path]
    files += [e.audio_path for e in w.journal_entries if e.audio_path]
    try:
        db.session.delete(w)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Wound %s could not be deleted", wound_id)
        flash("We couldn't delete that wound record. Nothing was changed. Please try again.", "error")
        return redirect(url_for("portal.wounds"))
    _remove_files(*files)
    flash(f"“{label}” and its photos were deleted.", "success")
    return redirect(url_for("portal.wounds"))


@bp.route("/treatments")
@patient_portal
def treatments(patient):
    from .treatment import render_tracker

    return render_tracker(patient)


@bp.route("/journal")
@patient_portal
def journal(patient):
    from .journal import render_journal

    return render_journal(patient)


@bp.route("/reminders")
@patient_portal
def reminders(patient):
    from .treatment import render_reminders

    return render_reminders(patient)


@bp.route("/reports")
@patient_portal
def reports(patient):
    """Medical Reports: generate a versioned PDF per wound, see every earlier version, keep history & medicines."""
    rows = []
    for w in (patient.wounds if patient else []):
        rows.append(dict(wound=w, photos=len(w.scans), valid=len(_valid_measurements(w.scans)),
                         reports=list(reversed(w.reports))))
    meds = list(patient.medications) if patient else []
    return render_template("portal/reports.html", patient=patient, rows=rows, history=patient.history if patient else None,
                           verified=[m for m in meds if m.verified], reported=[m for m in meds if not m.verified],
                           ai_ready=ai_is_configured())


def _own_report(report_id):
    """The report, only if it belongs to a patient record owned by the signed-in account (404 otherwise)."""
    r = db.session.get(MedicalReport, report_id)
    if not r or r.patient.doctor_id != current_user.id or r.wound.patient_id != r.patient_id:
        abort(404)
    return r


@bp.route("/reports/generate", methods=["POST"])
@login_required
def report_generate():
    """New report version for one wound. Patients and clinicians alike may only use wounds they own (404 otherwise)."""
    w = _own_wound(request.form.get("wound_id", type=int) or 0)
    back = url_for("portal.reports") if current_user.role == "patient" else url_for("main.wound_detail", wound_id=w.id)
    try:
        r = create_report(w.patient, w, current_user, use_ai=bool(request.form.get("use_ai")))
    except Exception:  # noqa: BLE001 - report the failure; nothing is half-saved (create_report rolls back)
        current_app.logger.exception("Report generation failed for wound %s", w.id)
        db.session.rollback()
        from . import notifications

        notifications.report_failed(w)
        notifications.commit_quietly()
        flash("The report could not be generated. Nothing was saved. Please try again.", "error")
        return redirect(back)
    from . import notifications

    notifications.report_ready(r)
    notifications.commit_quietly()
    flash(f"Report {r.report_no} (version {r.version}) generated. Earlier versions are kept.", "success")
    return redirect(url_for("portal.report_view", report_id=r.id))


@bp.route("/reports/<int:report_id>")
@login_required
def report_view(report_id):
    r = _own_report(report_id)
    return render_template("portal/report_view.html", patient=r.patient, r=r, snap=r.data,
                           filename=report_filename(r), clinician=current_user.role != "patient",
                           versions=list(reversed(r.wound.reports)))


@bp.route("/reports/<int:report_id>/pdf")
@login_required
def report_pdf(report_id):
    """The stored PDF. Served only through this ownership-checked route; inline for viewing/printing, or as a download."""
    r = _own_report(report_id)
    path = report_file(r)
    if not path or not os.path.exists(path):
        abort(404)
    resp = send_file(path, mimetype="application/pdf", as_attachment=bool(request.args.get("download")),
                     download_name=report_filename(r))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/reports/<int:report_id>/review", methods=["POST"])
@login_required
def report_review(report_id):
    """Clinician review of an existing report version. Patients cannot review their own reports.
    The snapshot is not changed; only the review section of that version's PDF is filled in."""
    if current_user.role == "patient":
        abort(403)
    r = _own_report(report_id)
    name = (request.form.get("reviewer_name") or current_user.name or "").strip()[:120]
    r.review_status = "reviewed"
    r.reviewer_name, r.reviewer_id = name, current_user.id
    r.review_comments = (request.form.get("review_comments") or "").strip()[:4000] or None
    r.reviewed_at = datetime.now()
    try:
        render_pdf(r)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Review of report %s failed", report_id)
        flash("The review could not be saved. Please try again.", "error")
    else:
        flash("Review saved and added to this report version.", "success")
    return redirect(url_for("portal.report_view", report_id=r.id))


@bp.route("/medical-history", methods=["POST"])
@patient_home
def history_save(patient):
    h = patient.history or MedicalHistory(patient_id=patient.id)
    for f in ("conditions", "allergies", "other"):
        setattr(h, f, (request.form.get(f) or "").strip()[:2000] or None)
    db.session.add(h)
    db.session.commit()
    flash("Medical history saved. It will appear in your next report.", "success")
    return redirect(url_for("portal.reports") + "#history")


@bp.route("/medications", methods=["POST"])
@patient_home
def medication_add(patient):
    """A medicine the patient says they take. Always stored as patient-reported: a patient cannot create
    a verified prescription, whatever the form says."""
    name = (request.form.get("name") or "").strip()[:120]
    if not name:
        flash("Enter the medicine name.", "error")
        return redirect(url_for("portal.reports") + "#medications")
    m = Medication(patient_id=patient.id, name=name, source="patient", verified_by=None,
                   start_date=_parse_date(request.form.get("start_date")),
                   **{f: (request.form.get(f) or "").strip()[:200] or None
                      for f in ("dosage", "frequency", "duration", "prescriber", "instructions")})
    db.session.add(m)
    db.session.commit()
    flash(f"{name} added as a patient-reported medicine.", "success")
    return redirect(url_for("portal.reports") + "#medications")


@bp.route("/medications/<int:med_id>/delete", methods=["POST"])
@patient_home
def medication_delete(patient, med_id):
    m = db.session.get(Medication, med_id)
    if not m or m.patient_id != patient.id:
        abort(404)
    if m.verified:  # prescriptions recorded by a clinician are not removed by the patient
        abort(403)
    db.session.delete(m)
    db.session.commit()
    flash("Medicine removed.", "success")
    return redirect(url_for("portal.reports") + "#medications")


@bp.route("/patients/<int:patient_id>/prescriptions", methods=["POST"])
@login_required
def prescription_add(patient_id):
    """A verified prescription, recorded by a clinician account for one of its own patients."""
    if current_user.role == "patient":
        abort(403)
    p = db.session.get(Patient, patient_id)
    if not p or p.doctor_id != current_user.id:
        abort(404)
    name = (request.form.get("name") or "").strip()[:120]
    back = request.form.get("report_id", type=int)
    if name:
        db.session.add(Medication(patient_id=p.id, name=name, source="prescribed", verified_by=current_user.id,
                                  start_date=_parse_date(request.form.get("start_date")),
                                  **{f: (request.form.get(f) or "").strip()[:200] or None
                                     for f in ("dosage", "frequency", "duration", "prescriber", "instructions")}))
        db.session.commit()
        flash("Prescription recorded. It appears in the next report version.", "success")
    else:
        flash("Enter the medicine name.", "error")
    if back:
        _own_report(back)
        return redirect(url_for("portal.report_view", report_id=back))
    return redirect(url_for("main.dashboard"))


@bp.route("/assistant")
@patient_portal
def assistant(patient):
    recent = []
    for w in (patient.wounds if patient else []):
        recent += [(s, w) for s in w.scans]
    recent.sort(key=lambda sw: sw[0].taken_at, reverse=True)
    return render_template("portal/assistant.html", patient=patient, recent=recent[:6])


@bp.route("/settings")
@patient_portal
def settings(patient):
    from .settings import render_settings

    return render_settings(patient)


@bp.route("/notifications")
@patient_portal
def notifications(patient):
    from .notifications import render_page

    return render_page(patient)


@bp.route("/help")
@patient_portal
def help(patient):  # noqa: A001 - endpoint name "portal.help" is used by the sidebar
    from .support import render_help

    return render_help(patient)


# Sections that are not built yet would get an honest "coming soon" page (templates/portal/coming_soon.html) that
# points to what already exists. Every sidebar section is built now, so the list is empty.
PLANNED = {}


def _planned_view(key):
    def view(patient):
        return render_template("portal/coming_soon.html", patient=patient, page=PLANNED[key])
    view.__name__ = key
    return patient_portal(view)


for _key in PLANNED:
    bp.add_url_rule(f"/{_key}", endpoint=_key, view_func=_planned_view(_key))
