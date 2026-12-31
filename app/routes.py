import csv
import io
import json
import os
import uuid
from datetime import date, datetime, timedelta

import cv2
import numpy as np
import sqlalchemy as sa
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from . import ai, db
from .analysis import analyze_image
from .analysis.progress import healing_summary, narrative
from .analysis.segmentation import review_message
from .tracking import comparison as tracking_comparison
from .tracking import (DERIVED_KINDS, assessment_for, clear_scale, correct_with_box, correct_with_trace, rerun,
                       review_closure, set_scale, update_assessment)
from .models import (
    ETIOLOGIES,
    EXUDATE_LEVELS,
    SCALE_SOURCES,
    TREATMENT_EVENTS,
    Patient,
    Scan,
    ScaffoldTreatment,
    Wound,
)

bp = Blueprint("main", __name__)


# ----------------------------------------------------------------- helpers


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def _parse_float(value, default=None):
    try:
        v = float(value)
        return v if np.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _parse_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _next_or(default):
    nxt = request.form.get("next") or request.args.get("next") or ""
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


def _own_patient(patient_id):
    p = db.session.get(Patient, patient_id)
    if not p or p.doctor_id != current_user.id:
        abort(404)
    return p


def _own_wound(wound_id):
    w = db.session.get(Wound, wound_id)
    if not w or w.patient.doctor_id != current_user.id:
        abort(404)
    return w


def _own_scan(scan_id):
    s = db.session.get(Scan, scan_id)
    if not s or s.wound.patient.doctor_id != current_user.id:
        abort(404)
    return s


def checkin_photos(scan):
    """All photos of a check-in (main first) and how closely their measured areas agree."""
    photos = [scan] + list(scan.views)
    areas = [p.area_cm2 for p in photos if p.area_cm2]
    spread = None
    if len(areas) >= 2:
        mean = sum(areas) / len(areas)
        spread = (max(areas) - min(areas)) / 2 / mean * 100 if mean else None
    return {"photos": photos, "spread": spread, "n_measured": len(areas)}


def _upload_dir():
    return current_app.config["UPLOAD_FOLDER"]


def _remove_files(*paths):
    for rel in paths:
        if rel:
            try:
                os.remove(os.path.join(_upload_dir(), rel))
            except OSError:
                pass


# ----------------------------------------------------------------- dashboard


@bp.route("/")
@login_required
def dashboard():
    if current_user.role == "patient":
        return redirect(url_for("portal.home"))
    patients = current_user.patients.order_by(Patient.name).all()
    rows, alerts = [], []
    for p in patients:
        for w in p.wounds:
            summary = healing_summary(w.scans, w.treatments)
            rows.append(dict(patient=p, wound=w, summary=summary))
            for level, msg in summary["alerts"]:
                if level in ("critical", "warning"):
                    alerts.append(dict(level=level, msg=msg, patient=p, wound=w))
    alerts.sort(key=lambda a: a["level"] != "critical")
    stats = dict(
        patients=len(patients),
        active=sum(1 for r in rows if r["wound"].status == "active"),
        healed=sum(1 for r in rows if r["wound"].status == "healed"),
        scans=sum(r["summary"]["n_scans"] for r in rows),
    )
    return render_template(
        "dashboard.html",
        rows=rows,
        alerts=alerts,
        stats=stats,
        backend=current_app.extensions["segmenter"].backend,
    )


# ----------------------------------------------------------------- patients


@bp.route("/patients", methods=["GET", "POST"])
@login_required
def patients():
    if request.method == "POST":
        mrn = request.form.get("mrn", "").strip()
        name = request.form.get("name", "").strip()
        if not mrn or not name:
            flash("Medical record number and name are required.", "error")
        elif current_user.patients.filter_by(mrn=mrn).first():
            flash(f"A patient with MRN {mrn} already exists.", "error")
        else:
            p = Patient(
                doctor_id=current_user.id,
                mrn=mrn,
                name=name,
                dob=_parse_date(request.form.get("dob")),
                sex=request.form.get("sex") or None,
                diabetic=bool(request.form.get("diabetic")),
                notes=request.form.get("notes", "").strip() or None,
            )
            db.session.add(p)
            db.session.commit()
            flash(f"Patient {p.name} added.", "success")
            return redirect(url_for("main.patient_detail", patient_id=p.id))
    q = request.args.get("q", "").strip()
    query = current_user.patients
    if q:
        like = f"%{q}%"
        query = query.filter((Patient.name.ilike(like)) | (Patient.mrn.ilike(like)))
    return render_template("patients.html", patients=query.order_by(Patient.name).all(), q=q)


@bp.route("/patients/<int:patient_id>", methods=["GET", "POST"])
@login_required
def patient_detail(patient_id):
    p = _own_patient(patient_id)
    if request.method == "POST":  # add wound
        label = request.form.get("label", "").strip()
        if not label:
            flash("Give the wound a label, e.g. 'Left heel ulcer'.", "error")
        else:
            w = Wound(
                patient_id=p.id,
                label=label,
                location=request.form.get("location", "").strip() or None,
                etiology=request.form.get("etiology") or None,
                onset_date=_parse_date(request.form.get("onset_date")),
            )
            db.session.add(w)
            db.session.commit()
            flash("Wound added. Upload a baseline photo next.", "success")
            return redirect(url_for("main.wound_detail", wound_id=w.id))
    wounds = [(w, healing_summary(w.scans, w.treatments)) for w in p.wounds]
    return render_template("patient.html", patient=p, wounds=wounds, etiologies=ETIOLOGIES)


@bp.route("/patients/<int:patient_id>/delete", methods=["POST"])
@login_required
def patient_delete(patient_id):
    p = _own_patient(patient_id)
    for w in p.wounds:
        for s in w.scans:
            remove_scan_files(s)
    db.session.delete(p)
    db.session.commit()
    flash("Patient record deleted.", "success")
    return redirect(url_for("main.patients"))


# ----------------------------------------------------------------- wounds


@bp.route("/wounds/<int:wound_id>")
@login_required
def wound_detail(wound_id):
    w = _own_wound(wound_id)
    if current_user.role == "patient":
        return redirect(url_for("portal.home", wound=w.id))
    summary = healing_summary(w.scans, w.treatments)
    return render_template(
        "wound.html",
        wound=w,
        summary=summary,
        events=TREATMENT_EVENTS,
        exudate_levels=EXUDATE_LEVELS,
        today=date.today().isoformat(),
    )


@bp.route("/wounds/<int:wound_id>/status", methods=["POST"])
@login_required
def wound_status(wound_id):
    w = _own_wound(wound_id)
    w.status = "healed" if w.status == "active" else "active"
    db.session.commit()
    flash(f"Wound marked {w.status}.", "success")
    return redirect(url_for("main.wound_detail", wound_id=w.id))


@bp.route("/wounds/<int:wound_id>/treatments", methods=["POST"])
@login_required
def add_treatment(wound_id):
    w = _own_wound(wound_id)
    applied_on = _parse_date(request.form.get("applied_on"))
    event = request.form.get("event", "application")
    if not applied_on or event not in TREATMENT_EVENTS:
        flash("Enter a valid date and event type.", "error")
        return redirect(_next_or(url_for("main.wound_detail", wound_id=w.id)))
    collagen = _parse_int(request.form.get("collagen_pct"))
    alginate = _parse_int(request.form.get("alginate_pct"))
    if collagen is not None and alginate is None:
        alginate = 100 - collagen
    pain = _parse_int(request.form.get("pain_score"))
    t = ScaffoldTreatment(
        wound_id=w.id,
        applied_on=applied_on,
        event=event,
        product=request.form.get("product", "").strip() or None,
        lot_number=request.form.get("lot_number", "").strip() or None,
        collagen_pct=collagen,
        alginate_pct=alginate,
        scaffold_size_cm2=_parse_float(request.form.get("scaffold_size_cm2")),
        exudate=request.form.get("exudate") if request.form.get("exudate") in EXUDATE_LEVELS else None,
        infection_signs=bool(request.form.get("infection_signs")),
        pain_score=max(0, min(10, pain)) if pain is not None else None,
        notes=request.form.get("notes", "").strip() or None,
        created_by=current_user.id,
    )
    db.session.add(t)
    db.session.commit()
    flash("Scaffold treatment recorded.", "success")
    return redirect(_next_or(url_for("main.wound_detail", wound_id=w.id) + "#treatments"))


@bp.route("/treatments/<int:treatment_id>/delete", methods=["POST"])
@login_required
def delete_treatment(treatment_id):
    t = db.session.get(ScaffoldTreatment, treatment_id)
    if not t or t.wound.patient.doctor_id != current_user.id:
        abort(404)
    wid = t.wound_id
    db.session.delete(t)
    db.session.commit()
    flash("Treatment entry deleted.", "success")
    return redirect(_next_or(url_for("main.wound_detail", wound_id=wid) + "#treatments"))


# ----------------------------------------------------------------- scans


MAX_PHOTOS = 5  # photos per check-in: the first is measured, the rest are extra views


def _clamp_roi(vals, bgr):
    if not vals or len(vals) != 4 or any(v is None for v in vals) or vals[2] <= 4 or vals[3] <= 4:
        return None
    x, y, rw, rh = (int(round(v)) for v in vals)
    H, W = bgr.shape[:2]
    x, y = max(0, min(x, W - 1)), max(0, min(y, H - 1))
    return (x, y, min(rw, W - x), min(rh, H - y))


def read_scan_uploads(default_ppc):
    """Parse the scan-upload form (1-5 photos). Returns (list of save_scan kwargs, error or None).

    Per-photo marks come from the JSON field ``photo_marks`` ([{roi:[x,y,w,h]|null, ppc, calibrated}]);
    the single-photo fields roi_x/roi_y/roi_w/roi_h + calibrated are still accepted for the first photo.
    """
    files = [f for f in request.files.getlist("image") if f and f.filename]
    if not files:
        return None, "Choose a JPG, PNG, BMP, WEBP or TIFF image."
    if len(files) > MAX_PHOTOS:
        return None, f"Upload at most {MAX_PHOTOS} photos at a time."
    try:
        marks = json.loads(request.form.get("photo_marks") or "[]")
        marks = marks if isinstance(marks, list) else []
    except ValueError:
        marks = []
    base_ppc = _parse_float(request.form.get("px_per_cm"), default_ppc)
    if not base_ppc or base_ppc <= 0:
        base_ppc = default_ppc
    taken = (request.form.get("taken_at") or "").strip()
    try:  # the form always sends the capture date (pre-filled, editable); only API clients may omit it
        taken_at = datetime.strptime(taken, "%Y-%m-%dT%H:%M") if taken else datetime.now()
    except ValueError:
        return None, "Enter the date and time the photo was taken."
    if taken_at > datetime.now() + timedelta(minutes=5):
        return None, "The date a photo was taken can't be in the future. Enter the day it was actually taken."
    notes = request.form.get("notes", "").strip() or None

    uploads = []
    for i, f in enumerate(files):
        ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
        label = f"Photo {i + 1}" if len(files) > 1 else "That file"
        if ext not in current_app.config["ALLOWED_EXTENSIONS"]:
            return None, f"{label} is not a JPG, PNG, BMP, WEBP or TIFF image."
        bgr = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            return None, f"{label} could not be read as an image."
        mark = marks[i] if i < len(marks) and isinstance(marks[i], dict) else None
        ppc, calibrated, scale_source = base_ppc, False, None
        if mark is not None:
            roi_vals = mark.get("roi")
            roi = _clamp_roi([_parse_float(v) for v in roi_vals] if isinstance(roi_vals, list) else None, bgr)
            mppc = _parse_float(mark.get("ppc"))
            if mark.get("calibrated") and mppc and mppc > 0:
                ppc, calibrated = mppc, True
                scale_source = mark.get("scale_source") if mark.get("scale_source") in SCALE_SOURCES else "manual-ruler"
        elif i == 0:
            roi = _clamp_roi([_parse_float(request.form.get(k)) for k in ("roi_x", "roi_y", "roi_w", "roi_h")], bgr)
            calibrated = request.form.get("calibrated") == "1"
            scale_source = "manual-ruler" if calibrated else None
        else:
            roi = None
        uploads.append(dict(bgr=bgr, px_per_cm=ppc, roi=roi, taken_at=taken_at,
                            notes=notes if i == 0 else None, calibrated=calibrated, scale_source=scale_source))
    return uploads, None


def save_scan_set(wound, uploads, user_id=None):
    """Analyse every photo of one check-in. The first is the main scan; the rest are its extra views."""
    main = save_scan(wound, user_id=user_id, **uploads[0])
    for up in uploads[1:]:
        save_scan(wound, user_id=user_id, parent_id=main.id, **up)
    try:  # tracking state (detected / possible closure / inconclusive); never loses the upload
        update_assessment(main, uploads[0]["bgr"])
        # An older photo added later becomes the "previous photo" of the one taken after it: re-check that one.
        from .tracking import _next_tracked

        later = _next_tracked(wound.id, main)
        if later is not None:
            update_assessment(later)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Tracking assessment failed for scan %s", main.id)
    return main


def save_scan(wound, bgr, px_per_cm, roi=None, taken_at=None, notes=None, user_id=None, calibrated=False,
              parent_id=None, scale_source=None):
    """Run the analysis pipeline on an image and persist the files + Scan row."""
    result = analyze_image(bgr, current_app.extensions["segmenter"], px_per_cm, roi)
    folder = os.path.join(_upload_dir(), str(wound.id))
    os.makedirs(folder, exist_ok=True)
    stem = uuid.uuid4().hex
    rel = lambda suffix: f"{wound.id}/{stem}{suffix}"  # noqa: E731
    # Re-encoding drops EXIF metadata (GPS, device ids) from the stored photo.
    cv2.imwrite(os.path.join(_upload_dir(), rel(".jpg")), bgr, [cv2.IMWRITE_JPEG_QUALITY, 93])
    cv2.imwrite(os.path.join(_upload_dir(), rel("_mask.png")), result["mask"])
    cv2.imwrite(os.path.join(_upload_dir(), rel("_overlay.jpg")), result["overlay"], [cv2.IMWRITE_JPEG_QUALITY, 90])
    scan = Scan(
        wound_id=wound.id,
        parent_id=parent_id,
        taken_at=taken_at or datetime.now(),
        image_path=rel(".jpg"),
        mask_path=rel("_mask.png"),
        overlay_path=rel("_overlay.jpg"),
        px_per_cm=px_per_cm,
        calibrated=bool(calibrated),
        scale_source=(scale_source or "manual-ruler") if calibrated else None,
        scale_confirmed_at=datetime.now() if calibrated else None,
        notes=notes,
        created_by=user_id,
        **{k: result[k] for k in (
            "method", "confidence", "area_cm2", "perimeter_cm", "length_cm", "width_cm",
            "granulation_pct", "slough_pct", "necrotic_pct", "epithelial_pct",
        )},
    )
    db.session.add(scan)
    db.session.commit()
    return scan


@bp.route("/wounds/<int:wound_id>/scans/new", methods=["GET", "POST"])
@login_required
def new_scan(wound_id):
    w = _own_wound(wound_id)
    default_ppc = current_app.config["DEFAULT_PX_PER_CM"]
    if request.method == "POST":
        uploads, error = read_scan_uploads(default_ppc)
        if error:
            flash(error, "error")
            return redirect(request.url)
        scan = save_scan_set(w, uploads, user_id=current_user.id)
        if not scan.area_cm2:  # failed detection: no area is stored (older rows hold 0)
            why = review_message(scan.method)
            flash((f"No measurement was taken: {why} " if why else "No wound region was detected. ")
                  + "Correct it on this photo below (draw a box around the wound), or upload a new one.", "error")
        elif scan.calibrated:
            flash(f"Scan analysed: {scan.area_cm2:.2f} cm² (confirmed scale).", "success")
        else:
            flash("Scan analysed: wound outline found. No confirmed scale, so no measurement in cm².", "success")
        return redirect(url_for("main.scan_detail", scan_id=scan.id))
    # Each photo needs its own scale: the previous photo's px/cm says nothing about this camera distance.
    return render_template(
        "scan_new.html", wound=w, default_ppc=default_ppc, now=datetime.now().strftime("%Y-%m-%dT%H:%M")
    )


@bp.route("/scans/<int:scan_id>")
@login_required
def scan_detail(scan_id):
    s = _own_scan(scan_id)
    if s.parent_id:
        return redirect(url_for("main.scan_detail", scan_id=s.parent_id))
    if current_user.role == "patient":
        return redirect(url_for("portal.scan", scan_id=s.id))
    scans = s.wound.scans
    idx = scans.index(s)
    baseline = scans[0]
    prev = scans[idx - 1] if idx > 0 else None
    return render_template("scan.html", scan=s, baseline=baseline, prev=prev, checkin=checkin_photos(s),
                           tracking=assessment_for(s), compare=tracking_comparison(s))


@bp.route("/scans/<int:scan_id>/correct", methods=["POST"])
@login_required
def scan_correct(scan_id):
    """Correct the analysis of a stored photo: a box drawn on it, a clinician-traced outline, or a fresh
    automatic run. The photo is never replaced and the previous result is kept in the history."""
    s = _own_scan(scan_id)
    main = s.parent or s
    back = _next_or(url_for("main.scan_detail", scan_id=main.id))
    mode = request.form.get("mode", "box")
    info = {}
    if mode == "trace":
        # A traced outline is a person confirming the wound edge (not an AI result); it is labelled with
        # who traced it. Patients may trace their own photos when the automatic edge can't be found.
        try:
            points = json.loads(request.form.get("points") or "[]")
        except ValueError:
            points = []
        kind = "patient-trace" if current_user.role == "patient" else "manual-trace"
        ok, reasons = correct_with_trace(s, points if isinstance(points, list) else [], current_user.id, kind=kind)
    elif mode == "rerun":
        ok, reasons, info = rerun(s, current_user.id)
    else:
        full = cv2.imread(os.path.join(_upload_dir(), s.image_path), cv2.IMREAD_COLOR)
        if full is None:
            abort(404)
        roi = _clamp_roi([_parse_float(request.form.get(k)) for k in ("roi_x", "roi_y", "roi_w", "roi_h")], full)
        if roi is None:
            flash("Draw a box around the wound on the photo first.", "error")
            return redirect(back)
        ok, reasons, info = correct_with_box(s, roi, current_user.id)
    if ok:
        from . import notifications

        notifications.measurement(main)
        notifications.commit_quietly()
        if mode == "trace":
            msg = "Outline saved from the edge you traced (labelled as traced by hand, not detected by the AI)"
        elif mode == "rerun":
            msg = "Recalculated from the automatic re-analysis"
        else:
            msg = "Recalculated from the box you drew: the AI found the wound edge inside it"
        msg += f": {s.area_cm2:.2f} cm²." if s.calibrated else " (no confirmed scale, so the size is not in cm²)."
        if mode == "box":
            msg += " Please check the outline on the photo; if it doesn't follow the wound edge, trace it yourself."
        flash(msg + " The previous result is kept in the analysis history.", "success")
    else:
        why = " ".join(r["detail"] for r in reasons) or "The new outline did not pass validation."
        action = next((r["action"] for r in reasons if r.get("action")), None)
        flash(f"Nothing was changed: {why}" + (f" {action}" if action else ""), "error")
    return redirect(back)


@bp.route("/scans/<int:scan_id>/reference", methods=["POST"])
@login_required
def scan_reference(scan_id):
    """Look for a ruler or calibration sticker in a stored photo. Returns a suggestion only (JSON)."""
    s = _own_scan(scan_id)
    main = s.parent or s
    bgr = cv2.imread(os.path.join(_upload_dir(), main.image_path), cv2.IMREAD_COLOR)
    if bgr is None:
        return jsonify(error="The stored photo could not be read."), 404
    return jsonify(_reference_payload(bgr))


@bp.route("/scans/<int:scan_id>/scale", methods=["POST"])
@login_required
def scan_scale(scan_id):
    """Apply a scale the user has checked and confirmed on this photo (a detected ruler/sticker line they
    accepted, or a ruler line they drew), or remove one. The px/cm is computed here from the line drawn on
    the photo and the length it covers; the wound outline itself is not changed."""
    s = _own_scan(scan_id)
    main = s.parent or s
    back = _next_or(url_for("main.scan_detail", scan_id=main.id))
    if request.form.get("action") == "clear":
        clear_scale(main, current_user.id)
        db.session.commit()
        flash("Scale removed. The outline is kept; physical measurement is unavailable until a scale is confirmed.",
              "success")
        return redirect(back)
    vals = [_parse_float(request.form.get(k)) for k in ("x1", "y1", "x2", "y2", "cm")]
    if None in vals or vals[4] <= 0 or vals[4] > 30:
        flash("Mark the ruler on the photo and choose how many cm the line covers.", "error")
        return redirect(back)
    x1, y1, x2, y2, cm = vals
    if request.form.get("confirmed") != "1":
        flash("Confirm that the line matches your ruler before the scale is applied.", "error")
        return redirect(back)
    source = request.form.get("source", "manual-ruler")
    ok, err = set_scale(main, float(np.hypot(x2 - x1, y2 - y1)) / cm, source, current_user.id)
    if not ok:
        db.session.rollback()
        flash(f"Nothing was changed: {err}", "error")
        return redirect(back)
    db.session.commit()
    from . import notifications

    notifications.measurement(main)
    notifications.commit_quietly()
    if main.has_measurement:
        flash(f"Scale confirmed ({main.px_per_cm:.1f} px/cm). Measured wound area: {main.area_cm2:.2f} cm². "
              "The previous result is kept in the analysis history.", "success")
    else:
        flash(f"Scale confirmed ({main.px_per_cm:.1f} px/cm). A measurement appears once the wound outline on "
              "this photo is validated.", "success")
    return redirect(back)


@bp.route("/scans/<int:scan_id>/closure", methods=["POST"])
@login_required
def scan_closure(scan_id):
    """A clinician confirms (or does not confirm) a possible wound closure. Patients cannot."""
    if current_user.role == "patient":
        abort(403)
    s = _own_scan(scan_id)
    main = s.parent or s
    err = review_closure(main, request.form.get("decision"), current_user, request.form.get("comment"))
    if err:
        flash(err, "error")
    else:
        flash("Closure confirmed and recorded." if main.assessment.closure_status == "confirmed"
              else "Recorded: closure not confirmed.", "success")
    return redirect(_next_or(url_for("main.scan_detail", scan_id=main.id)))


@bp.route("/scans/<int:scan_id>/delete", methods=["POST"])
@login_required
def scan_delete(scan_id):
    s = _own_scan(scan_id)
    wid = s.wound_id
    files = [f for x in [s, *s.views] for f in photo_files(x)]
    try:
        db.session.delete(s)  # the check-in and its extra views
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Scan %s could not be deleted", scan_id)
        flash("The scan could not be deleted. Nothing was changed; please try again.", "error")
        return redirect(_next_or(url_for("main.wound_detail", wound_id=wid)))
    _remove_files(*files)  # only once the records are gone
    flash("Scan deleted.", "success")
    return redirect(_next_or(url_for("main.wound_detail", wound_id=wid)))




def ensure_derived(scan, kind):
    """Create (once) and return a derived view of the scan.

    isolated   - wound in colour, surrounding healthy skin dimmed
    crop       - small square close-up of the isolated wound (thumbnails)
    zoom       - large close-up of the isolated wound (result viewer)
    tissuezoom - large close-up of the tissue-map overlay
    """
    from .analysis.measurement import crop_to_wound, isolate_wound

    rel = scan.derived_path(kind)
    path = os.path.join(_upload_dir(), rel)
    if not os.path.exists(path):
        img = cv2.imread(os.path.join(_upload_dir(), scan.image_path), cv2.IMREAD_COLOR)
        mask = cv2.imread(os.path.join(_upload_dir(), scan.mask_path), cv2.IMREAD_GRAYSCALE) if scan.mask_path else None
        if img is None or mask is None:
            return None
        if kind == "tissuezoom":
            overlay = cv2.imread(os.path.join(_upload_dir(), scan.overlay_path), cv2.IMREAD_COLOR)
            out = crop_to_wound(overlay if overlay is not None else img, mask, pad=1.2, out_size=720)
        else:
            iso = isolate_wound(img, mask)
            out = {"isolated": iso,
                   "crop": lambda: crop_to_wound(iso, mask),
                   "zoom": lambda: crop_to_wound(iso, mask, pad=1.2, out_size=800)}[kind]
            out = out() if callable(out) else out
        cv2.imwrite(path, out, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return rel


def photo_files(scan):
    """Files stored for one photo row: the photo, its mask and overlay, and cached derived views."""
    return [scan.image_path, scan.mask_path, scan.overlay_path, *(scan.derived_path(k) for k in DERIVED_KINDS),
            *(f for h in scan.history for f in (h.mask_path, h.overlay_path))]


def remove_scan_files(scan):
    for v in scan.views:
        remove_scan_files(v)
    _remove_files(*photo_files(scan))


def delete_photo(scan):
    """Delete one photograph and the analysis stored with it (measurements, tissue map, AI review, files).

    Only this photo goes: the wound record, other check-ins and treatments stay. If it is the main
    photo of a check-in that has extra views, the next view becomes that check-in's main photo (it
    was analysed when it was uploaded), so those photos are kept too. Healing progress and reports
    are computed from the remaining photos, so they update on their own.

    The database change is committed first; files are removed only afterwards. On a database error
    the session is rolled back, nothing changes and the error is re-raised.
    """
    sid, files = scan.id, photo_files(scan)
    heir = scan.views[0].id if scan.parent_id is None and scan.views else None
    note = scan.notes
    try:
        if heir:
            db.session.execute(sa.update(Scan).where(Scan.id == heir)
                               .values(parent_id=None, notes=sa.func.coalesce(Scan.notes, note)))
            db.session.execute(sa.update(Scan).where(Scan.parent_id == sid).values(parent_id=heir))
        db.session.expire_all()  # reload: the photo no longer has views to cascade to
        db.session.delete(db.session.get(Scan, sid))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise
    for rel in files:
        if not rel:
            continue
        try:
            os.remove(os.path.join(_upload_dir(), rel))
        except FileNotFoundError:
            pass
        except OSError:  # the record is gone; a leftover file is logged, not shown to anyone
            current_app.logger.warning("Could not remove %s after deleting photo %s", rel, sid)
    return heir


@bp.route("/scans/<int:scan_id>/file/<kind>")
@login_required
def scan_file(scan_id, kind):
    s = _own_scan(scan_id)
    if kind in DERIVED_KINDS:
        rel = ensure_derived(s, kind)
    else:
        rel = {"image": s.image_path, "overlay": s.overlay_path, "mask": s.mask_path}.get(kind)
    if not rel:
        abort(404)
    if request.args.get("download") and kind == "image":
        name = f"W-{s.wound_id:04d}_{s.taken_at:%Y-%m-%d_%H%M}_photo{s.id}.jpg"
        resp = send_from_directory(_upload_dir(), rel, as_attachment=True, download_name=name)
    else:
        resp = send_from_directory(_upload_dir(), rel)
    # Revalidate every time (the file's ETag answers with a cheap 304 when nothing changed). Photo ids can
    # be reused after a deletion and corrections write new files, so a cached copy must never be shown blindly.
    resp.headers["Cache-Control"] = "private, no-cache"
    return resp


# ----------------------------------------------------------------- OpenRouter AI


@bp.route("/photo-quality", methods=["POST"])
@login_required
def photo_quality():
    """Smart photo quality check for a photo the user has just selected.

    The image is decoded in memory and discarded: nothing is written to disk or the
    database, so rejected photos are never stored.
    """
    from .analysis.quality import assess

    f = request.files.get("image")
    if not f or not f.filename:
        return jsonify(error="No photo received."), 400
    bgr = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return jsonify(error="This file can't be read as an image. Use a JPG or PNG photo."), 400
    return jsonify(assess(bgr))


def _reference_payload(bgr):
    from .analysis.reference import detect_reference

    sticker_cm = current_app.config.get("REFERENCE_STICKER_CM", 2.0)
    r = detect_reference(bgr, sticker_cm)
    h, w = bgr.shape[:2]
    if r is None:
        return dict(found=False, width=w, height=h,
                    message="No ruler or calibration sticker was found. You can mark a ruler by hand, or keep the "
                            "photo without a physical measurement.")
    return dict(found=True, width=w, height=h, **r)


@bp.route("/photo-reference", methods=["POST"])
@login_required
def photo_reference():
    """Suggest a scale for a photo the user has just selected (ruler or calibration sticker).

    Nothing is stored and nothing is applied: the browser shows the suggested line, and the scale is
    used only if the user confirms it. The image is decoded in memory and discarded.
    """
    f = request.files.get("image")
    if not f or not f.filename:
        return jsonify(error="No photo received."), 400
    bgr = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return jsonify(error="This file can't be read as an image."), 400
    return jsonify(_reference_payload(bgr))


def _without_healing_claims(text):
    """The sentences of ``text`` that do not assert healing, shrinking or closure (hedged ones stay)."""
    import re

    from .chat import _HEALED_CLAIM, _HEALING_CLAIM, _HEDGE, _SMALLER_CLAIM

    if not isinstance(text, str):
        return ""
    keep = [x for x in re.split(r"(?<=[.!?])\s+", text.strip())
            if _HEDGE.search(x) or not any(rx.search(x) for rx in (_HEALING_CLAIM, _SMALLER_CLAIM, _HEALED_CLAIM))]
    return " ".join(keep).strip()


@bp.route("/scans/<int:scan_id>/ai", methods=["POST"])
@login_required
def scan_ai(scan_id):
    """Run (or re-run) the vision-model assessment for one scan."""
    s = _own_scan(scan_id)
    w = s.wound
    # Only valid (ruler-calibrated, outlined) measurements are trend data; others are not sent as sizes.
    scans_upto = [x for x in w.scans if x.taken_at <= s.taken_at and x.calibrated and (x.area_cm2 or 0) > 0]
    tx_upto = [t for t in w.treatments if t.applied_on <= s.taken_at.date()]
    # The previous analysed photo of this same wound (capture-date order) and the app's comparison with it.
    from .tracking import comparison as tracking_comparison

    cmp_ = tracking_comparison(s)
    previous = cmp_["older"] if cmp_ else None
    try:
        result, model = ai.analyze_scan(s, healing_summary(scans_upto, tx_upto), _upload_dir(),
                                        previous=previous, comparison=cmp_)
    except ai.AIError as exc:
        return jsonify(error=str(exc)), 502
    if isinstance(result, dict):  # which photo the comparison was made with, so it is never shown for another
        if previous is not None and isinstance(result.get("comparison_with_previous"), dict):
            cw = result["comparison_with_previous"]
            cw["previous_scan_id"] = previous.id
            cw["previous_photo_date"] = previous.taken_at.date().isoformat()
            # Photos show appearance, not healing: claims of healing, shrinking or closure are dropped.
            cw["patient_summary"] = _without_healing_claims(cw.get("patient_summary"))
            cw["visible_changes"] = [x for x in (cw.get("visible_changes") or [])
                                     if isinstance(x, str) and _without_healing_claims(x)]
        else:
            result["comparison_with_previous"] = None
    s.ai_analysis = json.dumps(result)
    s.ai_model = model[:80]
    s.ai_analyzed_at = datetime.now()
    db.session.commit()
    from . import notifications

    notifications.ai_analysis(s)
    notifications.commit_quietly()
    return jsonify(ok=True, model=s.ai_model)


@bp.route("/wounds/<int:wound_id>/ask", methods=["POST"])
@login_required
def wound_ask(wound_id):
    """AI assistant: answer a clinician's question about this wound."""
    w = _own_wound(wound_id)
    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or "").strip()
    if not question:
        return jsonify(error="Type a question first."), 400
    history = payload.get("history") if isinstance(payload.get("history"), list) else []
    try:
        answer, model = ai.ask_assistant(w, healing_summary(w.scans, w.treatments), question, history)
    except ai.AIError as exc:
        return jsonify(error=str(exc)), 502
    return jsonify(answer=answer, model=model)


# ----------------------------------------------------------------- reports & API


@bp.route("/api/wounds/<int:wound_id>/progress")
@login_required
def api_progress(wound_id):
    w = _own_wound(wound_id)
    return jsonify(healing_summary(w.scans, w.treatments))


@bp.route("/wounds/<int:wound_id>/report")
@login_required
def report(wound_id):
    w = _own_wound(wound_id)
    summary = healing_summary(w.scans, w.treatments)
    return render_template(
        "report.html",
        wound=w,
        patient=w.patient,
        summary=summary,
        narrative=narrative(summary, w),
        generated=datetime.now(),
    )


@bp.route("/wounds/<int:wound_id>/export.csv")
@login_required
def export_csv(wound_id):
    w = _own_wound(wound_id)
    buf = io.StringIO()
    out = csv.writer(buf)
    a0 = w.scans[0].area_cm2 if w.scans else None
    out.writerow([
        "scan_id", "taken_at", "area_cm2", "par_pct", "perimeter_cm", "length_cm", "width_cm",
        "granulation_pct", "slough_pct", "necrotic_pct", "epithelial_pct", "method", "confidence", "px_per_cm",
    ])
    for s in w.scans:
        par = round((a0 - s.area_cm2) / a0 * 100, 1) if a0 else ""
        out.writerow([
            s.id, s.taken_at.isoformat(timespec="minutes"), s.area_cm2, par, s.perimeter_cm, s.length_cm,
            s.width_cm, s.granulation_pct, s.slough_pct, s.necrotic_pct, s.epithelial_pct, s.method,
            s.confidence, s.px_per_cm,
        ])
    name = secure_filename(f"wound_{w.id}_{w.patient.mrn}_scans.csv") or f"wound_{w.id}.csv"
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})
