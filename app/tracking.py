"""Tracking state, manual correction and analysis history for stored photos.

Every function here works on one Scan that the caller has already loaded through the ownership checks
(_own_scan), so patient isolation stays in one place.
"""
import json
import os
import uuid
from datetime import datetime

import cv2
import numpy as np
from flask import current_app

from . import db
from .analysis import analyze_image
from .analysis.measurement import measure, render_overlay, tissue_map
from .analysis.quality import assess
from .analysis.segmentation import REVIEW_METHOD
from .analysis.tracking import assess_photo, failure_reasons, review_reason
from .models import ScanAnalysis, ScanAssessment, Scan

RESULT_FIELDS = ("method", "confidence", "area_cm2", "perimeter_cm", "length_cm", "width_cm",
                 "granulation_pct", "slough_pct", "necrotic_pct", "epithelial_pct")
DERIVED_KINDS = ("isolated", "crop", "zoom", "tissuezoom")
MIN_TRACE_PX = 150  # a traced outline smaller than this is a slip of the finger, not a wound


def _path(rel):
    return os.path.join(current_app.config["UPLOAD_FOLDER"], rel)


def load_photo(scan):
    return cv2.imread(_path(scan.image_path), cv2.IMREAD_COLOR)


def is_valid(scan):
    """A validated outline was measured on this photo (calibrated or not)."""
    return review_reason(scan.method) is None and (scan.area_cm2 or 0) > 0


def is_tracked(scan):
    """A validated outline on a photo the patient has not excluded from healing tracking.
    Automatic comparisons (previous reference, "compared with the scan before") use only these."""
    return is_valid(scan) and not scan.excluded_from_tracking


def _earlier(scan):
    return (Scan.query.filter(Scan.wound_id == scan.wound_id, Scan.parent_id.is_(None), Scan.id != scan.id,
                              db.or_(Scan.taken_at < scan.taken_at,
                                     db.and_(Scan.taken_at == scan.taken_at, Scan.id < scan.id)))
            .order_by(Scan.taken_at.desc(), Scan.id.desc()))


def previous_reference(scan):
    """The latest earlier photo of the same wound with a validated outline, ready for comparison."""
    prev = next((s for s in _earlier(scan) if is_tracked(s) and s.mask_path), None)
    if prev is None:
        return None
    bgr = load_photo(prev)
    mask = cv2.imread(_path(prev.mask_path), cv2.IMREAD_GRAYSCALE)
    if bgr is None or mask is None or not mask.any():
        return None
    valid = next((s for s in _earlier(scan) if is_tracked(s) and s.calibrated), None)
    return dict(bgr=bgr, mask=mask, scan_id=prev.id, valid_area=valid.area_cm2 if valid else None)


def update_assessment(scan, bgr=None, source=None, user_id=None):
    """(Re)compute the tracking state of a main photo and store it. Clinician closure decisions stay."""
    if scan.parent_id:
        return None
    bgr = load_photo(scan) if bgr is None else bgr
    quality = scan.detail.quality if scan.detail and scan.detail.quality else assess(bgr)
    prev = previous_reference(scan)
    out = assess_photo(bgr, scan.method, scan.area_cm2, scan.calibrated, quality, prev)
    if out["registration"] is not None and prev:
        out["registration"]["previous_scan_id"] = prev["scan_id"]
    if out["state"] == "inconclusive":  # with the stored confidence, for the specific wording
        out["reasons"] = failure_reasons(scan.method, scan.confidence, quality)
    a = scan.assessment or ScanAssessment(scan_id=scan.id)
    a.state = out["state"]
    a.reasons_json = json.dumps(out["reasons"])
    a.notes_json = json.dumps(out["notes"])
    a.registration_json = json.dumps(out["registration"]) if out["registration"] is not None else None
    if source:
        a.source = source
        if source.startswith("manual"):
            a.corrected_by, a.corrected_at = user_id, datetime.now()
    a.source = a.source or "auto"
    if a.closure_status not in ("confirmed", "not-confirmed"):  # a clinician's decision is never overwritten
        a.closure_status = out["closure_status"]
    if scan.assessment is None:
        db.session.add(a)
        scan.assessment = a
    db.session.commit()
    return a


def assessment_for(scan):
    """The stored assessment, computed on first view for photos uploaded before tracking existed."""
    if scan.assessment is not None or scan.parent_id:
        return scan.assessment
    try:
        return update_assessment(scan)
    except Exception:  # noqa: BLE001 - a view must not fail because an old photo can't be assessed
        current_app.logger.exception("Could not assess scan %s", scan.id)
        db.session.rollback()
        return None


def _archive(scan, user_id):
    """Copy the current result of a photo into its history before it is replaced."""
    a = scan.assessment
    db.session.add(ScanAnalysis(
        scan_id=scan.id, kind=(a.source if a else "auto"), px_per_cm=scan.px_per_cm, calibrated=scan.calibrated,
        mask_path=scan.mask_path, overlay_path=scan.overlay_path,
        analysed_at=(a.corrected_at if a and a.corrected_at else scan.created_at), created_by=user_id,
        roi_json=None, **{k: getattr(scan, k) for k in RESULT_FIELDS}))


def _store_result(scan, bgr, result, user_id, kind):
    """Write the new mask/overlay under new file names (old files stay with the history) and update."""
    _archive(scan, user_id)
    stem = uuid.uuid4().hex
    folder = os.path.dirname(scan.image_path)
    mask_rel, overlay_rel = f"{folder}/{stem}_mask.png", f"{folder}/{stem}_overlay.jpg"
    cv2.imwrite(_path(mask_rel), result["mask"])
    cv2.imwrite(_path(overlay_rel), result["overlay"], [cv2.IMWRITE_JPEG_QUALITY, 90])
    scan.mask_path, scan.overlay_path = mask_rel, overlay_rel
    for k in RESULT_FIELDS:
        setattr(scan, k, result[k])
    for k in DERIVED_KINDS:  # cached cut-outs were made from the old outline
        try:
            os.remove(_path(scan.derived_path(k)))
        except OSError:
            pass
    db.session.flush()
    update_assessment(scan, bgr, source=kind, user_id=user_id)


BOX_AGREEMENT = 0.75  # IoU an outline must keep when the same box is drawn a little larger


def _grown(roi, frac, w, h):
    x, y, rw, rh = roi
    dx, dy = int(round(rw * frac)), int(round(rh * frac))
    x0, y0 = max(0, x - dx), max(0, y - dy)
    return (x0, y0, min(w, x + rw + dx) - x0, min(h, y + rh + dy) - y0)


def box_agreement(bgr, segmenter, roi, mask):
    """How stable an outline found inside a drawn box is.

    A box only says roughly where the wound is; the edge must come from the photo. The same photo is
    segmented again with the box drawn 12 % and 25 % larger on each side. A real wound edge gives
    nearly the same outline (high overlap); an edge that is really a lighting gradient or a shadow moves
    with the box. Only larger boxes whose outline passed validation are compared: a refused one (it took
    in background or too much skin) says nothing about this edge. Returns (min IoU over the compared
    boxes, or None when none could be compared, list of IoUs).
    """
    h, w = bgr.shape[:2]
    a = mask > 0
    ious = []
    for frac in (0.12, 0.25):
        v = _grown(roi, frac, w, h)
        if v == tuple(roi):
            continue
        m, _, _, reason = segmenter.segment_detailed(bgr, v)
        if reason is not None:
            continue  # refused for the larger box: no confident alternative outline to compare with
        b = m > 0
        union = np.count_nonzero(a | b)
        ious.append(float(np.count_nonzero(a & b) / union) if union else 0.0)
    return (min(ious) if ious else None), ious


def correct_with_box(scan, roi, user_id, kind="manual-box"):
    """Re-analyse the stored photo using a box drawn on it as the region to search, or (roi None) run
    the automatic pipeline again. The box locates the wound; it is not the wound outline. Nothing
    changes unless the outline found passes the same validation as an automatic one and, for a box,
    stays consistent when the box is drawn a little larger. Returns (ok, reasons, info)."""
    bgr = load_photo(scan)
    if bgr is None:
        return False, [dict(key="missing", title="Photo file missing", detail="The stored photo could not be read.",
                            action=None, severity="poor")], {}
    seg = current_app.extensions["segmenter"]
    result = analyze_image(bgr, seg, scan.px_per_cm, roi)
    if review_reason(result["method"]) is not None or not result["area_cm2"]:
        return False, failure_reasons(result["method"], result["confidence"], None, boxed=roi is not None), {}
    info = {}
    if roi is not None:
        agree, ious = box_agreement(bgr, seg, roi, result["mask"])
        info = dict(agreement=agree, ious=ious)
        if agree is not None and agree < BOX_AGREEMENT:
            current_app.logger.info("Box outline on scan %s rejected: agreement %.2f (%s)", scan.id, agree, ious)
            return False, failure_reasons(f"{REVIEW_METHOD}:box-dependent", None, None, boxed=True), info
    _store_result(scan, bgr, result, user_id, kind)
    return True, [], info


def rerun(scan, user_id):
    """Run the current automatic pipeline again on the stored photo (no box)."""
    return correct_with_box(scan, None, user_id, kind="reanalysis")


MAX_TRACE_OF_PHOTO = 0.5  # a traced outline covering half the photo is not a wound outline


def correct_with_trace(scan, points, user_id, kind="manual-trace"):
    """An outline traced by hand along the wound edge (clinician: ``manual-trace``; patient:
    ``patient-trace``). ``points`` are [x, y] pixel coordinates on the stored photo.

    This is a person confirming the wound boundary, not an AI detection, and it is labelled as such.
    The physical size still needs a confirmed scale; without one no cm² value is reported."""
    bgr = load_photo(scan)
    if bgr is None:
        return False, [dict(key="missing", title="Photo file missing", detail="The stored photo could not be read.",
                            action=None, severity="poor")]
    h, w = bgr.shape[:2]
    try:
        pts = np.array([[float(x), float(y)] for x, y in points], np.float32)
    except (TypeError, ValueError):
        pts = np.zeros((0, 2), np.float32)
    if len(pts) < 3 or not np.isfinite(pts).all():
        return False, [dict(key="trace", title="Outline incomplete", detail="Trace all the way round the wound edge.",
                            action=None, severity="poor")]
    pts[:, 0] = np.clip(pts[:, 0], 0, w - 1)
    pts[:, 1] = np.clip(pts[:, 1], 0, h - 1)
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(pts).astype(np.int32)], 255)
    if np.count_nonzero(mask) < MIN_TRACE_PX:
        return False, [dict(key="trace", title="Outline too small", detail="The traced outline encloses almost no area.",
                            action=None, severity="poor")]
    if np.count_nonzero(mask) > MAX_TRACE_OF_PHOTO * h * w:
        return False, [dict(key="trace", title="Outline too large",
                            detail="The traced outline covers most of the photo. Trace only along the wound edge.",
                            action=None, severity="poor")]
    m = measure(mask, scan.px_per_cm)
    labels, pct = tissue_map(bgr, mask)
    result = dict(mask=mask, overlay=render_overlay(bgr, mask, labels, m), method="manual-trace", confidence=None,
                  **m, **pct)
    _store_result(scan, bgr, result, user_id, kind)
    return True, []


def review_closure(scan, decision, reviewer, comment=None):
    """Record a clinician's decision on closure for this photo. Returns an error message or None."""
    if decision not in ("confirmed", "not-confirmed"):
        return "Choose whether closure is confirmed."
    a = assessment_for(scan)
    if a is None:
        return "This photo has no tracking result to review."
    if a.state not in ("possible-closure", "inconclusive"):
        return "Closure can only be reviewed on a photo where no open wound was outlined."
    a.closure_status = decision
    a.closure_reviewer_id = reviewer.id
    a.closure_reviewer_name = reviewer.name
    a.closure_reviewed_at = datetime.now()
    a.closure_comment = (comment or "").strip()[:1000] or None
    db.session.commit()
    return None


def closure_events(wound):
    """Possible / confirmed closures of a wound in date order, for the graph and timeline."""
    out = []
    for s in wound.scans:
        a = assessment_for(s)
        if a and (a.state == "possible-closure" or a.closure_status == "confirmed"):
            out.append(dict(scan=s, assessment=a, confirmed=a.closure_status == "confirmed",
                            rejected=a.closure_status == "not-confirmed"))
    return out


TISSUES = (("granulation_pct", "Red (granulation-like) tissue"), ("slough_pct", "Yellow (slough-like) tissue"),
           ("necrotic_pct", "Dark (necrotic-like or scab) tissue"), ("epithelial_pct", "Pink (epithelial-like) tissue"))


SIZE_CHANGE_PCT = 10    # a smaller measured change is within what re-photographing the same wound can produce
TISSUE_CHANGE_PTS = 10  # tissue-colour shares are estimates; smaller shifts are not reported as visible changes


def _scale_gap(older, newer):
    """Plain wording for which of the two photos has no confirmed scale."""
    if not older.calibrated and not newer.calibrated:
        return "neither photo has a"
    return "the later photo has no" if not newer.calibrated else "the earlier photo has no"


def compare_scans(a, b):
    """What can honestly be said about two photos of the same wound, from the stored results only.

    The earlier photo (by capture date, then record id) is "older". Size is compared only when both
    photos have a validated outline and a confirmed scale; otherwise physical change is reported as
    unavailable and only visual observations (tissue colour shares, outline found or not) are given.
    Returns dict(older, newer, prev, days, size, size_note, tissue, messages); each message is
    {kind: measured|visual|unavailable|closure, tone: good|neutral|warn, text}.
    """
    if a is None or b is None or a.id == b.id:
        return None
    older, newer = sorted((a, b), key=lambda s: (s.taken_at, s.id))
    out = dict(older=older, newer=newer, prev=older, size=None, size_note=None, tissue=[], messages=[],
               days=(newer.taken_at.date() - older.taken_at.date()).days)

    def msg(kind, text, tone="neutral", short=None):
        out["messages"].append(dict(kind=kind, text=text, tone=tone, short=short or text))

    va, vb = is_valid(older), is_valid(newer)
    na = newer.assessment
    closure = bool(na and na.state == "possible-closure" and na.closure_status != "not-confirmed")
    if na and na.closure_status == "confirmed":
        msg("closure", "A clinician confirmed wound closure on the later photo.", "good", "Closure confirmed by a clinician")
    elif closure:
        msg("closure", "No identifiable open wound was found at the earlier wound location in the later photo. "
                       "This may indicate closure, but it requires clinical confirmation.", "good",
            "Possible closure (needs clinical confirmation)")

    # Physical measurement: only between two validated outlines that both have a confirmed scale.
    if va and vb and older.calibrated and newer.calibrated:
        diff = newer.area_cm2 - older.area_cm2
        pct = diff / older.area_cm2 * 100
        out["size"] = dict(prev=older.area_cm2, now=newer.area_cm2, diff=diff, pct=pct)
        nums = f"{older.area_cm2:.2f} → {newer.area_cm2:.2f} cm² ({pct:+.1f}%)"
        if pct <= -SIZE_CHANGE_PCT:
            msg("measured", f"Measured wound area has decreased compared with the earlier measurement: {nums}.", "good",
                f"Measured area {pct:+.1f}% (decreased)")
        elif pct >= SIZE_CHANGE_PCT:
            msg("measured", f"Measured wound area has increased compared with the earlier measurement: {nums}. "
                            "Mention this to your care team.", "warn", f"Measured area {pct:+.1f}% (increased)")
        else:
            msg("measured", f"No significant change in measured wound area: {nums}. Changes under "
                            f"{SIZE_CHANGE_PCT}% can come from re-photographing alone.", short=f"Measured area {pct:+.1f}% (no significant change)")
    elif va and vb:
        gap = _scale_gap(older, newer)
        out["size_note"] = (f"The size change can't be measured because {gap} confirmed ruler or reference-sticker "
                            "scale. Without one, the wound's size in a photo depends on how close the camera was.")
        msg("unavailable", f"Physical measurement unavailable because {gap} confirmed ruler or reference-sticker "
                           "scale, so no size change or percentage is calculated.",
            short="Size change not measurable (no confirmed scale)")
    elif not (closure and va and not vb):
        which = "either photo" if not va and not vb else "the later photo" if not vb else "the earlier photo"
        msg("unavailable", f"No validated wound outline on {which}, so the two photos can't be compared for size "
                           "or tissue. Correcting the outline on that photo makes a comparison possible.",
            short=f"Not comparable: no validated outline on {which}")

    # Visual observations: tissue colour shares (estimates; independent of camera distance, not of lighting).
    if va and vb:
        for key, label in TISSUES:
            x, y = getattr(older, key), getattr(newer, key)
            if x is not None and y is not None and (x >= 5 or y >= 5):
                out["tissue"].append(dict(label=label, prev=x, now=y, diff=y - x))
        big = [t for t in out["tissue"] if abs(t["diff"]) >= TISSUE_CHANGE_PTS]
        if big:
            parts = "; ".join(f"{t['label'].lower()} {t['prev']:.0f}% → {t['now']:.0f}%" for t in big)
            msg("visual", "Visible changes detected in the wound's appearance compared with the earlier photo "
                          f"(colour estimate): {parts}.", short="Visible change in tissue colours")
        else:
            msg("visual", "No significant visual change detected in the wound's tissue colours compared with "
                          "the earlier photo.", short="No significant visual change")
    return out


def comparison(scan):
    """This photo versus the previous photo of the same wound with a validated outline."""
    if not is_tracked(scan) or scan.parent_id:
        return None
    prev = next((s for s in _earlier(scan) if is_tracked(s)), None)
    return compare_scans(prev, scan) if prev is not None else None


def set_scale(scan, px_per_cm, source, user_id):
    """Apply a scale the person confirmed (a detected ruler/sticker they accepted, or a ruler line they drew)
    and measure the stored outline with it. The outline is not re-detected; the previous result stays in
    the history. Returns (ok, error message or None)."""
    from .models import SCALE_SOURCES

    if scan.parent_id:
        return False, "The scale is set on the main photo of a check-in."
    if source not in SCALE_SOURCES or not px_per_cm or not (2 <= px_per_cm <= 5000):
        return False, "That scale isn't plausible. Mark at least 1 cm of the ruler and choose its length."
    bgr = load_photo(scan)
    if bgr is None:
        return False, "The stored photo could not be read."
    _archive(scan, user_id)
    scan.px_per_cm, scan.calibrated = float(px_per_cm), True
    scan.scale_source, scan.scale_confirmed_at = source, datetime.now()
    mask = cv2.imread(_path(scan.mask_path), cv2.IMREAD_GRAYSCALE) if scan.mask_path else None
    if is_valid(scan) and mask is not None and mask.any():
        m = measure(mask, scan.px_per_cm)
        for k in ("area_cm2", "perimeter_cm", "length_cm", "width_cm"):  # the outline and overlay are unchanged
            setattr(scan, k, m[k])
    db.session.flush()
    update_assessment(scan, bgr)
    return True, None


def clear_scale(scan, user_id):
    """Remove a confirmed scale (confirmed by mistake): the photo goes back to outline only."""
    if scan.parent_id or not scan.calibrated:
        return
    _archive(scan, user_id)
    scan.calibrated, scan.scale_source, scan.scale_confirmed_at = False, None, None
    db.session.flush()
    update_assessment(scan)


# --------------------------------------------------------------------------- which wound a photo shows
def needs_wound_check(scan):
    """Ask the patient "is this the same wound?" only when the app tried to match this photo with the
    previous photo of the selected wound and could not. A matched photo, a first photo, an extra view and
    a photo the patient already confirmed are never asked about."""
    if scan.parent_id or scan.wound_check:
        return False
    a = scan.assessment
    reg = a.registration if a else None
    return bool(reg) and not reg.get("ok")


def confirm_wound(scan):
    scan.wound_check, scan.wound_check_at = "confirmed", datetime.now()
    db.session.commit()


def _next_tracked(wound_id, scan):
    """The first main photo of a wound taken after ``scan``: its comparison depends on what comes before it."""
    q = (Scan.query.filter(Scan.wound_id == wound_id, Scan.parent_id.is_(None), Scan.id != scan.id,
                           db.or_(Scan.taken_at > scan.taken_at,
                                  db.and_(Scan.taken_at == scan.taken_at, Scan.id > scan.id)))
         .order_by(Scan.taken_at, Scan.id))
    return q.first()


def move_to_wound(scan, target, user_id):
    """Move a check-in (with its extra views) to another wound of the same patient.

    Nothing is copied or deleted. The tracking comparison is recomputed for this photo and for the photo
    that follows it in both wounds, because their "previous photo" changes. The caller checks ownership of
    both the scan and the target wound. Returns an error message or None.
    """
    from .models import JournalPhoto

    if scan.parent_id:
        return "Move the main photo of this check-in instead."
    if target.id == scan.wound_id:
        return "This photo already belongs to that wound."
    if target.patient_id != scan.wound.patient_id:
        return "That wound was not found."
    if JournalPhoto.query.filter_by(scan_id=scan.id).first():
        return ("This photo is attached to a journal entry for this wound. Remove it from the journal entry "
                "first, then move it.")
    old_wound_id = scan.wound_id
    old_next = _next_tracked(old_wound_id, scan)
    scan.wound_id = target.id
    for v in scan.views:
        v.wound_id = target.id
    scan.wound_check, scan.wound_check_at = "confirmed", datetime.now()
    db.session.commit()
    for s in (scan, old_next, _next_tracked(target.id, scan)):
        if s is not None:
            try:
                update_assessment(s, user_id=user_id)
            except Exception:  # noqa: BLE001 - a missing photo file must not undo the move
                current_app.logger.exception("Tracking update failed for scan %s after a move", s.id)
    return None


# --------------------------------------------------------------------------- visual healing progress (no ruler needed)
VISUAL_SERIES = (("granulation_pct", "Red (granulation-like)", "gran"), ("slough_pct", "Yellow (slough-like)", "slough"),
                 ("necrotic_pct", "Dark (necrotic-like or scab)", "necro"), ("epithelial_pct", "Pink (new-skin-like)", "epi"))


def _smooth_path(pts):
    """SVG path through the points with a monotone cubic curve (as d3's curveMonotoneX): it never rises
    above or dips below the real values between two photos, so the smoothing adds no invented data."""
    n = len(pts)
    if n < 2:
        return ""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    h = [xs[i + 1] - xs[i] or 1e-6 for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [d[0]] + [0.0] * (n - 2) + [d[-1]]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0:
            p_ = (d[i - 1] * h[i] + d[i] * h[i - 1]) / (h[i - 1] + h[i])
            m[i] = (1 if d[i] > 0 else -1) * min(abs(d[i - 1]), abs(d[i]), 0.5 * abs(p_)) * 2
    out = [f"M{xs[0]:.1f},{ys[0]:.1f}"]
    for i in range(n - 1):
        c1 = (xs[i] + h[i] / 3, ys[i] + m[i] * h[i] / 3)
        c2 = (xs[i + 1] - h[i] / 3, ys[i + 1] - m[i + 1] * h[i] / 3)
        out.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {xs[i + 1]:.1f},{ys[i + 1]:.1f}")
    return " ".join(out)


def visual_progress(wound, width=720, height=300):
    """How the wound's appearance changed across its analysed photos, from the stored analyses only.

    A photo counts when its wound outline was validated (found automatically or corrected by hand) and it
    is not excluded from tracking; its tissue-colour shares are the values stored by its own analysis.
    Nothing is interpolated or estimated: photos without an outline are listed as not analysed, never
    plotted. Sizes are not used here (they need a confirmed ruler scale, see the physical measurement).
    Returns dict(points, skipped, pairs, latest, chart, first, last, days).
    """
    scans = list(wound.scans)
    number = {s.id: i + 1 for i, s in enumerate(scans)}
    points, skipped = [], []
    for s in scans:
        a = s.assessment
        if s.excluded_from_tracking:
            skipped.append(dict(scan=s, number=number[s.id], reason="Left out of tracking by you"))
        elif not is_valid(s):
            closure = a is not None and a.state == "possible-closure" and a.closure_status != "not-confirmed"
            skipped.append(dict(scan=s, number=number[s.id], reason=(
                "Possible closure: needs your care team to confirm" if closure
                else "Wound outline not found, so its appearance was not analysed (not counted as healed)")))
        elif any(getattr(s, k) is None for k, _, _ in VISUAL_SERIES):
            skipped.append(dict(scan=s, number=number[s.id], reason="No tissue-colour result stored for this photo"))
        else:
            points.append(dict(scan=s, id=s.id, number=number[s.id], date=s.taken_at,
                               values={k: float(getattr(s, k)) for k, _, _ in VISUAL_SERIES}))

    pairs = []
    for older, newer in zip(points, points[1:]):
        c = compare_scans(older["scan"], newer["scan"])
        vis = [m for m in c["messages"] if m["kind"] in ("visual", "closure")]
        pairs.append(dict(older=older, newer=newer, days=c["days"], changes=c["tissue"],
                          message=vis[0] if vis else None))

    out = dict(points=points, skipped=skipped, pairs=pairs, latest=pairs[-1] if pairs else None, chart=None,
               first=points[0]["date"] if points else None, last=points[-1]["date"] if points else None,
               days=(points[-1]["date"].date() - points[0]["date"].date()).days if points else 0)
    if len(points) < 2:
        return out

    # Chart geometry (inline SVG): x = photos in capture order, y = share of the outlined wound area (0-100 %).
    left, right, top, bottom = 52, 24, 18, 48
    pw, ph = width - left - right, height - top - bottom
    # Evenly spaced in capture order (each labelled with its date): photos taken minutes apart would
    # otherwise sit on top of each other.
    xs = [left + pw * i / (len(points) - 1) for i in range(len(points))]

    def y(v):
        return top + ph * (1 - max(0.0, min(100.0, v)) / 100)

    series = []
    for key, label, cls in VISUAL_SERIES:
        dots = [dict(x=round(x, 1), y=round(y(p["values"][key]), 1), v=p["values"][key], number=p["number"],
                     date=p["date"]) for x, p in zip(xs, points)]
        series.append(dict(key=key, label=label, cls=cls, dots=dots,
                           path=" ".join(f"{d['x']},{d['y']}" for d in dots),
                           curve=_smooth_path([(d["x"], d["y"]) for d in dots])))
    step = max(1, -(-len(points) // 8))  # at most ~8 date labels
    ticks = [dict(x=round(x, 1), label=p["date"].strftime("%d %b"), number=p["number"])
             for i, (x, p) in enumerate(zip(xs, points)) if i % step == 0 or i == len(points) - 1]
    grid = [dict(y=round(y(v), 1), label=f"{v}%") for v in (0, 25, 50, 75, 100)]
    out["chart"] = dict(width=width, height=height, left=left, right=width - right, top=top, bottom=height - bottom,
                        series=series, ticks=ticks, grid=grid)
    return out
