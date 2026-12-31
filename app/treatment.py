"""Treatment Tracker: treatments, medicines, dressing history, care timeline, Care Reminders and the
treatment-healing correlation.

Rules this module keeps:
- Every record belongs to the signed-in patient; a wound id from a form is accepted only if it is theirs.
- Nothing is suggested or prescribed: names, doses, dressing types and dates are whatever the patient saved.
- Wound sizes come only from saved photo analyses with a confirmed scale (``Scan.measured``). Treatment
  records never create or change a measurement, and Healing Progress calculations are not touched.
- Observations describe what was recorded; they never say a treatment caused a change.
- A dressing is "missed" only if the patient confirmed it; otherwise a passed planned date is "no record".
"""
from datetime import date, datetime, timedelta
from statistics import median

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import db
from .models import (DRESSING_EVENTS, MED_ADHERENCE, MED_CATEGORIES, MED_ROUTES, MED_STOP_REASONS, REMINDER_KINDS,
                     TREATMENT_CATEGORIES, CareActivity, CareReminder, Medication, Patient, ScaffoldTreatment, Treatment,
                     Wound)
from .family import active_patient
from .reports import wound_code
from .tracking import SIZE_CHANGE_PCT

bp = Blueprint("care", __name__, url_prefix="/my/care")

TABS = ("overview", "treatments", "medications", "dressings", "timeline", "correlation", "summary")
TIMELINE_KINDS = {"treatment": "Treatments", "medication": "Medications", "dressing": "Dressing changes",
                  "measurement": "Wound measurements", "photo": "Wound photos", "review": "Clinical reviews",
                  "symptom": "Symptoms (patient-reported)"}
SOURCES = {"patient": "Patient-entered", "ai": "AI image analysis", "clinician": "Clinician-verified"}
CAVEAT = ("This is an automated observation from your saved records, not a clinical conclusion. A change in measured "
          "area does not show that a treatment caused it.")


# --------------------------------------------------------------------------- small helpers


def _today():
    return date.today()


def _d(v):
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return False  # present but invalid


def _txt(name, n=500):
    return (request.form.get(name) or "").strip()[:n] or None


def _fmt(d):
    return d.strftime("%d %b %Y") if d else "—"


def _patient():
    if current_user.role != "patient":
        abort(403)
    p = active_patient()
    if p is None:
        abort(404)
    return p


def _wound_of(patient, wound_id, required=True):
    """The wound only if it belongs to this patient."""
    if not wound_id:
        if required:
            return False
        return None
    w = db.session.get(Wound, wound_id)
    if not w or w.patient_id != patient.id:
        abort(404)
    return w


def _log(patient, kind, ref, action, summary, wound_id=None, notify_as=None):
    from .notifications import treatment_event

    db.session.add(CareActivity(patient_id=patient.id, wound_id=wound_id, kind=kind, ref_id=ref, action=action,
                                summary=(summary or "")[:300]))
    treatment_event(patient, kind, ref, notify_as or action, summary, wound_id)  # committed with the change


def _back(tab, wound_id=None, anchor=""):
    args = {"tab": tab}
    if wound_id:
        args["wound"] = wound_id
    nxt = request.form.get("next") or request.args.get("next")
    if nxt and nxt.startswith("/my/") and "//" not in nxt:
        return redirect(nxt)
    return redirect(url_for("portal.treatments", **args) + anchor)


def _own(model, rec_id, patient):
    r = db.session.get(model, rec_id)
    if r is None:
        abort(404)
    owner = r.patient_id if hasattr(r, "patient_id") else r.wound.patient_id
    if owner != patient.id:
        abort(404)
    return r


def _diff(a, b):
    return b != a


def _same(a, b):
    return (a or "").strip().casefold() == (b or "").strip().casefold()


# Duplicate protection: the same record saved twice (double click, resubmitted form) is not added again.
# Only identical entries count; a genuinely new course of the same medicine has a different start date.
def _duplicate_med(patient, f):
    return next((m for m in patient.medications if not m.archived and _same(m.name, f["name"])
                 and m.start_date == f["start_date"] and m.wound_id == f["wound_id"]
                 and _same(m.dosage, f["dosage"]) and _same(m.frequency, f["frequency"])), None)


def _duplicate_treatment(patient, f):
    return (Treatment.query.filter_by(patient_id=patient.id, wound_id=f["wound_id"], start_date=f["start_date"], archived=False)
            .filter(db.func.lower(Treatment.name) == (f["name"] or "").strip().lower()).first())


def _duplicate_dressing(f):
    return next((t for t in ScaffoldTreatment.query.filter_by(wound_id=f["wound_id"], applied_on=f["applied_on"], event=f["event"]).all()
                 if not t.archived and _same(t.dressing_type, f["dressing_type"]) and _same(t.performed_by, f["performed_by"])), None)


# --------------------------------------------------------------------------- queries


def meds_for(patient, wound=None, include_archived=False):
    """Medicines for the patient; for one wound: those linked to it plus those not linked to any wound."""
    out = []
    for m in patient.medications:
        if m.archived and not include_archived:
            continue
        if wound is not None and m.wound_id not in (None, wound.id):
            continue
        out.append(m)
    return sorted(out, key=lambda m: (m.start_date or date.min, m.id), reverse=True)


def treatments_for(patient, wound=None, include_archived=False):
    q = Treatment.query.filter_by(patient_id=patient.id)
    if wound is not None:
        q = q.filter_by(wound_id=wound.id)
    if not include_archived:
        q = q.filter_by(archived=False)
    return q.order_by(Treatment.start_date.desc(), Treatment.id.desc()).all()


def dressings_for(patient, wound=None, include_archived=False):
    wounds = [wound] if wound is not None else patient.wounds
    out = []
    for w in wounds:
        out += [t for t in (w.all_treatments if include_archived else w.treatments)]
    return sorted(out, key=lambda t: (t.applied_on, t.id), reverse=True)


def reminders_for(patient, wound=None, include_done=True):
    q = CareReminder.query.filter_by(patient_id=patient.id, archived=False).filter(
        db.or_(CareReminder.status.is_(None), CareReminder.status != "cancelled"))
    if wound is not None:
        q = q.filter(db.or_(CareReminder.wound_id == wound.id, CareReminder.wound_id.is_(None)))
    if not include_done:
        q = q.filter(CareReminder.done_at.is_(None))
    return q.order_by(CareReminder.due_on, CareReminder.id).all()


# --------------------------------------------------------------------------- dressing consistency


def dressing_consistency(dressings, today=None):
    """Recorded dressings and the planned dates the patient saved, with the outcome of each plan.

    A planned date is checked against the next recorded dressing only:
      on-time      - a dressing was recorded on or before the planned date
      late         - the next dressing was recorded after the planned date
      missed       - the patient confirmed the planned change was missed
      no-record    - the planned date has passed and nothing was recorded (NOT assumed missed)
      upcoming / due-today
    """
    today = today or _today()
    rows = sorted(dressings, key=lambda t: (t.applied_on, t.id))
    plans = []
    for i, t in enumerate(rows):
        if not t.next_due:
            continue
        nxt = next((r for r in rows[i + 1:] if r.applied_on > t.applied_on), None)
        if t.next_status == "missed":
            state = "missed"
        elif nxt and nxt.applied_on <= t.next_due:
            state = "on-time"
        elif nxt:
            state = "late"
        elif t.next_due < today:
            state = "no-record"
        elif t.next_due == today:
            state = "due-today"
        else:
            state = "upcoming"
        plans.append({"from_id": t.id, "wound_id": t.wound_id, "planned": t.next_due, "state": state,
                      "recorded": nxt.applied_on if nxt else None,
                      "days_late": (nxt.applied_on - t.next_due).days if state == "late" else None})
    gaps = [(b.applied_on - a.applied_on).days for a, b in zip(rows, rows[1:]) if b.applied_on > a.applied_on]
    return {
        "recorded": rows, "plans": plans,
        "interval_median": median(gaps) if gaps else None, "interval_min": min(gaps) if gaps else None,
        "interval_max": max(gaps) if gaps else None, "n_gaps": len(gaps),
        "counts": {k: sum(1 for p in plans if p["state"] == k) for k in
                   ("on-time", "late", "missed", "no-record", "upcoming", "due-today")},
    }


PLAN_LABELS = {"on-time": "Recorded on time", "late": "Recorded after the planned date", "missed": "Missed (you confirmed)",
               "no-record": "Planned date passed · no record saved", "upcoming": "Planned", "due-today": "Planned for today"}


# --------------------------------------------------------------------------- correlation


def _area(s):
    return round(s.area_cm2, 2)


def period(wound, start, end, label="", today=None):
    """What was recorded for one wound between two dates (inclusive), with plain observations."""
    today = today or _today()
    scans = [s for s in wound.scans if start <= s.taken_at.date() <= end]
    valid = [s for s in scans if s.measured]
    dress = [t for t in wound.treatments if start <= t.applied_on <= end]
    treats = [t for t in Treatment.query.filter_by(wound_id=wound.id, archived=False).all()
              if t.start_date <= end and t.end_for_period(today) >= start]
    meds = [m for m in meds_for(wound.patient, wound)
            if m.start_date and m.start_date <= end and (m.end_date or today) >= start]
    out = {"label": label, "start": start.isoformat(), "end": end.isoformat(), "photos": len(scans),
           "valid": len(valid), "unmeasured": len(scans) - len(valid), "dressings": len(dress),
           "treatments": [t.name for t in treats], "medications": [m.name for m in meds],
           "first": None, "last": None, "change": None, "observations": []}
    obs = out["observations"]
    if valid:
        out["first"] = {"date": valid[0].taken_at.date().isoformat(), "area": _area(valid[0]), "scan_id": valid[0].id}
        out["last"] = {"date": valid[-1].taken_at.date().isoformat(), "area": _area(valid[-1]), "scan_id": valid[-1].id}
    if len(valid) >= 2:
        a, b = valid[0].area_cm2, valid[-1].area_cm2
        diff, pct = b - a, (b - a) / a * 100
        out["change"] = {"cm2": round(diff, 2), "pct": round(pct, 1), "days": (valid[-1].taken_at.date() - valid[0].taken_at.date()).days}
        if abs(pct) < SIZE_CHANGE_PCT:
            obs.append(("neutral", f"Measured wound area changed by less than {SIZE_CHANGE_PCT}% between {_fmt(valid[0].taken_at)} "
                                   f"({a:.2f} cm²) and {_fmt(valid[-1].taken_at)} ({b:.2f} cm²), which is within normal photo-to-photo variation."))
        else:
            word = "decreased" if diff < 0 else "increased"
            obs.append(("good" if diff < 0 else "warn", f"Measured wound area {word} from {a:.2f} cm² on {_fmt(valid[0].taken_at)} "
                                                       f"to {b:.2f} cm² on {_fmt(valid[-1].taken_at)} ({diff:+.2f} cm², {pct:+.1f}%)."))
    elif len(valid) == 1:
        obs.append(("neutral", f"Only one valid measurement falls in this period ({valid[0].area_cm2:.2f} cm² on "
                               f"{_fmt(valid[0].taken_at)}), so no change can be described."))
    else:
        obs.append(("neutral", "No valid measurement is available for this period."))
    if out["unmeasured"]:
        obs.append(("neutral", f"{out['unmeasured']} photo{'s' if out['unmeasured'] != 1 else ''} in this period "
                               f"{'have' if out['unmeasured'] != 1 else 'has'} no confirmed ruler or sticker scale, so "
                               f"{'they are' if out['unmeasured'] != 1 else 'it is'} not counted as measurements."))
    obs.append(("neutral", f"{len(dress)} dressing record{'s are' if len(dress) != 1 else ' is'} available for this period."
                if dress else "No dressing records were saved for this period (this does not mean no dressing was changed)."))
    if len(valid) < 2:
        obs.append(("neutral", "More follow-up photos with a confirmed scale are needed to describe a trend."))
    return out


def latest_trend(wound):
    valid = [s for s in wound.scans if s.measured]
    if len(valid) < 2:
        return None
    p = period(wound, valid[-2].taken_at.date(), valid[-1].taken_at.date(), "Latest two measurements")
    return p["observations"][0][1] if p["change"] else None


def chart_data(patient, wound, today=None):
    """Everything the treatment-healing chart draws, for one wound. Sizes only from measured photos."""
    today = today or _today()
    photos, meas = [], []
    for s in wound.scans:
        item = {"id": s.id, "date": s.taken_at.date().isoformat(), "measured": s.measured, "outlined": s.outlined,
                "url": url_for("portal.scan", scan_id=s.id), "img": url_for("main.scan_file", scan_id=s.id, kind="image"),
                "unconfirmed_date": bool(s.date_issue)}
        photos.append(item)
        if s.measured:
            meas.append(dict(item, area=_area(s), length=round(s.length_cm or 0, 1), width=round(s.width_cm or 0, 1),
                             scale=s.scale_label))
    treats = []
    for t in treatments_for(patient, wound):
        key, label = t.status(today)
        treats.append({"id": t.id, "name": t.name, "category": t.category_label, "start": t.start_date.isoformat(),
                       "end": (t.completed_on or t.expected_end or today).isoformat(),
                       "end_kind": "completed" if t.completed_on else "expected" if t.expected_end else "open",
                       "status": label, "clinician": t.clinician, "review": t.review_date.isoformat() if t.review_date else None,
                       "description": t.description, "period": period(wound, t.start_date, t.end_for_period(today), t.name, today)})
    meds = []
    for m in meds_for(patient, wound):
        meds.append({"id": m.id, "name": m.name, "dosage": m.dosage, "frequency": m.frequency, "route": m.route,
                     "start": m.start_date.isoformat() if m.start_date else None,
                     "end": m.end_date.isoformat() if m.end_date else None, "status": m.status(today)[1],
                     "linked": m.wound_id == wound.id, "source": "Clinician-verified" if m.verified else "Patient-entered"})
    dress = [{"id": t.id, "date": t.applied_on.isoformat(), "event": t.event_label, "type": t.dressing_type or t.product,
              "by": t.performed_by, "next": t.next_due.isoformat() if t.next_due else None, "notes": t.notes,
              "observations": t.observations} for t in wound.treatments]
    reviews = []
    for r in wound.reports:
        if r.review_status == "reviewed" and r.reviewed_at:
            reviews.append({"date": r.reviewed_at.date().isoformat(), "title": f"Report {r.report_no} reviewed",
                            "by": r.reviewer_name, "comments": r.review_comments})
    for s in wound.scans:
        a = s.assessment
        if a and a.closure_status and a.closure_reviewed_at:
            reviews.append({"date": a.closure_reviewed_at.date().isoformat(), "title": f"Closure {a.closure_label.lower()}",
                            "by": a.closure_reviewer_name, "comments": a.closure_comment})
    dates = [x["date"] for x in photos + dress + reviews] + [t["start"] for t in treats] + [t["end"] for t in treats] + \
            [m[k] for m in meds for k in ("start", "end") if m[k]]
    plans = [{"date": p["planned"].isoformat(), "state": p["state"], "label": PLAN_LABELS[p["state"]]}
             for p in dressing_consistency(wound.treatments, today)["plans"]]
    dates += [p["date"] for p in plans]
    return {"wound": {"id": wound.id, "label": wound.label, "code": wound_code(wound.id)}, "today": today.isoformat(),
            "photos": photos, "measurements": meas, "treatments": treats, "medications": meds, "dressings": dress,
            "plans": plans, "reviews": reviews, "range": [min(dates), max(dates + [today.isoformat()])] if dates else None}


# --------------------------------------------------------------------------- timeline


def _ev(at, kind, wound, title, desc="", status=None, link=None, source="patient", date_only=True):
    if isinstance(at, date) and not isinstance(at, datetime):
        at = datetime.combine(at, datetime.min.time())
    return {"at": at, "date_only": date_only, "kind": kind, "kind_label": TIMELINE_KINDS.get(kind, kind),
            "wound_id": wound.id if wound else None, "wound": wound.label if wound else "Not linked to a wound",
            "title": title, "desc": desc, "status": status, "link": link, "source": SOURCES[source]}


def timeline(patient, wound=None, start=None, end=None, kinds=None, today=None):
    today = today or _today()
    wounds = [wound] if wound is not None else list(patient.wounds)
    wmap = {w.id: w for w in patient.wounds}
    ev = []
    tlink = lambda t: url_for("portal.treatments", tab="treatments", wound=t.wound_id) + f"#tr-{t.id}"
    for t in treatments_for(patient, wound, include_archived=True):
        w = wmap.get(t.wound_id)
        ev.append(_ev(t.start_date, "treatment", w, f"Treatment started: {t.name}", t.category_label, t.status(today)[1], tlink(t)))
        if t.completed_on:
            ev.append(_ev(t.completed_on, "treatment", w, f"Treatment completed: {t.name}", t.category_label, "Completed", tlink(t)))
        if t.review_date:
            ev.append(_ev(t.review_date, "review", w, f"Review date for {t.name}",
                          f"Saved review date{(' with ' + t.clinician) if t.clinician else ''}",
                          "Planned" if t.review_date >= today else "Date passed", tlink(t)))
    for m in meds_for(patient, wound, include_archived=True):
        w = wmap.get(m.wound_id)
        mlink = url_for("portal.treatments", tab="medications") + f"#med-{m.id}"
        src = "clinician" if m.verified else "patient"
        detail = " · ".join(x for x in (m.dosage, m.frequency, m.route) if x)
        if m.start_date:
            ev.append(_ev(m.start_date, "medication", w, f"Medication started: {m.name}", detail, m.status(today)[1], mlink, src))
        else:
            ev.append(_ev(m.created_at, "medication", w, f"Medication added: {m.name}", (detail + " · no start date saved").strip(" ·"),
                          m.status(today)[1], mlink, src, date_only=False))
        if m.end_date:
            ev.append(_ev(m.end_date, "medication", w, f"Medication end date: {m.name}", detail,
                          "Ended" if m.end_date < today else "Planned end", mlink, src))
    for t in dressings_for(patient, wound):
        w = wmap.get(t.wound_id)
        bits = [x for x in (t.dressing_type or t.product, ("by " + t.performed_by) if t.performed_by else None,
                            ("next " + _fmt(t.next_due)) if t.next_due else None) if x]
        ev.append(_ev(t.applied_on, "dressing", w, t.event_label, " · ".join(bits), None,
                      url_for("portal.treatments", tab="dressings", wound=t.wound_id) + f"#dr-{t.id}"))
    acts = CareActivity.query.filter_by(patient_id=patient.id).filter(CareActivity.action.in_(("updated", "archived", "restored")))
    if wound is not None:
        acts = acts.filter_by(wound_id=wound.id)
    kind_of = {"treatment": "treatment", "medication": "medication", "dressing": "dressing"}
    for a in acts.all():
        if a.kind in kind_of:
            ev.append(_ev(a.created_at, kind_of[a.kind], wmap.get(a.wound_id), a.summary, f"Record {a.action}", None, None,
                          date_only=False))
    for w in wounds:
        for s in w.scans:
            link = url_for("portal.scan", scan_id=s.id)
            if s.measured:
                ev.append(_ev(s.taken_at, "measurement", w, f"Valid measurement: {s.area_cm2:.2f} cm²",
                              f"{s.length_cm:.1f} × {s.width_cm:.1f} cm · {s.scale_label}", "Measured", link, "ai", False))
            else:
                ev.append(_ev(s.taken_at, "photo", w, "Wound photo uploaded",
                              "Outline found · no confirmed scale, not a measurement" if s.outlined else "No measurement recorded",
                              "Date unconfirmed" if s.date_issue else None, link, "patient", False))
            d = s.detail
            if d and d.has_symptoms:
                bits = ([f"pain {d.pain_score}/10"] if d.pain_score is not None else []) + \
                       [label.lower() for label, v in d.reported if v] + ([d.other_symptoms] if d.other_symptoms else [])
                ev.append(_ev(s.taken_at, "symptom", w, "Symptoms noted with photo",
                              ", ".join(bits) if bits else "No listed symptoms reported", "Patient-reported", link, "patient", False))
        for je in w.journal_entries:  # Daily Wound Journal (patient-reported), shown as context only
            if je.is_draft:
                continue
            bits = ([f"pain {je.pain}/10"] if je.pain is not None else []) +                    [f"{label.lower()} {sl.lower()}" for _, label, _, sl in je.reported]
            ev.append(_ev(je.when, "symptom", w, "Daily Wound Journal entry" + (f": {je.title}" if je.title else ""),
                          ", ".join(bits) or (je.observation or "")[:140], "Patient-reported",
                          url_for("journal.view", eid=je.id), "patient", not je.entry_time))
        for r in w.reports:
            if r.review_status == "reviewed" and r.reviewed_at:
                ev.append(_ev(r.reviewed_at, "review", w, f"Report {r.report_no} reviewed by {r.reviewer_name or 'a clinician'}",
                              r.review_comments or "", "Reviewed", url_for("portal.report_view", report_id=r.id), "clinician", False))
            ev.append(_ev(r.created_at, "review", w, f"Medical report {r.report_no} generated", f"Version {r.version}",
                          "Reviewed" if r.review_status == "reviewed" else "Not reviewed yet",
                          url_for("portal.report_view", report_id=r.id), "patient", False))
            ev[-1]["source"] = "Generated from saved records"
        for s in w.scans:
            a = s.assessment
            if a and a.closure_status and a.closure_reviewed_at:
                ev.append(_ev(a.closure_reviewed_at, "review", w, f"Closure {a.closure_label.lower()}",
                              a.closure_comment or "", None, url_for("portal.scan", scan_id=s.id), "clinician", False))
    if start:
        ev = [e for e in ev if e["at"].date() >= start]
    if end:
        ev = [e for e in ev if e["at"].date() <= end]
    if kinds:
        ev = [e for e in ev if e["kind"] in kinds]
    ev.sort(key=lambda e: (e["at"], e["kind"]), reverse=True)
    return ev


# --------------------------------------------------------------------------- smart summary


def smart_summary(patient, wound=None, start=None, end=None, today=None):
    """Organised summary of saved records in a date range. Each line says where it came from."""
    today = today or _today()
    start = start or date(1900, 1, 1)
    end = end or today
    inr = lambda d: d is not None and start <= d <= end
    wounds = [wound] if wound is not None else list(patient.wounds)
    sec = {"treatments": [], "medications": [], "dressings": [], "measurements": [], "appearance": [],
           "symptoms": [], "clinician": [], "missing": []}
    trs = [t for t in treatments_for(patient, wound) if t.start_date <= end and t.end_for_period(today) >= start]
    for t in trs:
        bits = [f"{t.category_label}", f"started {_fmt(t.start_date)}"]
        bits.append(f"completed {_fmt(t.completed_on)}" if t.completed_on else
                    f"expected end {_fmt(t.expected_end)}" if t.expected_end else "no end date saved")
        if t.clinician:
            bits.append(f"by {t.clinician}")
        sec["treatments"].append((f"{t.name} ({t.wound.label})", "; ".join(bits), "patient"))
        if not t.review_date and not t.completed_on:
            sec["missing"].append(f"No review date saved for treatment “{t.name}”.")
    mds = [m for m in meds_for(patient, wound) if (m.start_date or m.created_at.date()) <= end and (m.end_date or today) >= start]
    for m in mds:
        dates = (f"{_fmt(m.start_date)} – {_fmt(m.end_date) if m.end_date else 'no end date saved'}" if m.start_date
                 else "start date not saved")
        sec["medications"].append((m.name, " · ".join(x for x in (m.dosage, m.frequency, m.route, dates) if x),
                                   "clinician" if m.verified else "patient"))
        if not m.start_date:
            sec["missing"].append(f"No start date saved for medication “{m.name}”.")
    for w in wounds:
        ds = [t for t in w.treatments if inr(t.applied_on)]
        if ds:
            c = dressing_consistency(ds, today)
            line = f"{len(ds)} dressing record{'s' if len(ds) != 1 else ''} between {_fmt(ds[0].applied_on)} and {_fmt(ds[-1].applied_on)}"
            if c["interval_median"] is not None:
                line += f"; recorded every {c['interval_median']:g} days (median, from saved dates)"
            sec["dressings"].append((w.label, line, "patient"))
            nr = [p for p in dressing_consistency(w.treatments, today)["plans"] if p["state"] == "no-record" and inr(p["planned"])]
            if nr:
                sec["missing"].append(f"{w.label}: {len(nr)} planned dressing date(s) passed with no dressing record saved.")
        scans = [s for s in w.scans if inr(s.taken_at.date())]
        valid = [s for s in scans if s.measured]
        if valid:
            p = period(w, start if start.year > 1900 else valid[0].taken_at.date(), end, w.label, today)
            vals = ", ".join(f"{_area(s)} cm² ({_fmt(s.taken_at)})" for s in valid)
            sec["measurements"].append((w.label, f"{len(valid)} valid measurement{'s' if len(valid) != 1 else ''}: {vals}. "
                                        + p["observations"][0][1], "ai"))
        elif scans:
            sec["measurements"].append((w.label, f"{len(scans)} photo(s) in this range, none with a confirmed scale, so no measurement.", "ai"))
            sec["missing"].append(f"{w.label}: no valid (scale-confirmed) measurement in this date range.")
        else:
            sec["missing"].append(f"{w.label}: no photos in this date range.")
        outl = [s for s in scans if s.outlined and s.granulation_pct is not None]
        if len(outl) >= 2:
            a, b = outl[0], outl[-1]
            sec["appearance"].append((w.label, f"AI tissue colour estimate, {_fmt(a.taken_at)} → {_fmt(b.taken_at)}: red granulation "
                                      f"{a.granulation_pct:.0f}% → {b.granulation_pct:.0f}%, yellow slough {a.slough_pct:.0f}% → "
                                      f"{b.slough_pct:.0f}%, dark necrotic {a.necrotic_pct:.0f}% → {b.necrotic_pct:.0f}%.", "ai"))
        for s in scans:
            ai = s.ai
            if isinstance(ai, dict) and (ai.get("patient_summary") or ai.get("summary")):
                sec["appearance"].append((f"{w.label} · {_fmt(s.taken_at)}", ai.get("patient_summary") or ai.get("summary"), "ai"))
            d = s.detail
            if d and d.has_symptoms:
                bits = ([f"pain {d.pain_score}/10"] if d.pain_score is not None else []) + [l.lower() for l, v in d.reported if v]
                sec["symptoms"].append((f"{w.label} · {_fmt(s.taken_at)}", ", ".join(bits) or "none of the listed symptoms", "patient"))
        for je in w.journal_entries:
            if not je.is_draft and inr(je.entry_date):
                bits = ([f"pain {je.pain}/10"] if je.pain is not None else []) + [f"{l.lower()} {sl.lower()}" for _, l, _, sl in je.reported]
                sec["symptoms"].append((f"{w.label} · journal {_fmt(je.entry_date)}", ", ".join(bits) or "no listed changes reported", "patient"))
        for r in w.reports:
            if r.review_status == "reviewed" and r.reviewed_at and inr(r.reviewed_at.date()):
                sec["clinician"].append((f"Report {r.report_no}", f"Reviewed by {r.reviewer_name or 'a clinician'} on "
                                         f"{_fmt(r.reviewed_at)}" + (f": {r.review_comments}" if r.review_comments else ""), "clinician"))
    for m in mds:
        if m.verified:
            sec["clinician"].append((m.name, "Prescription recorded by a clinician account.", "clinician"))
    if not trs:
        sec["missing"].append("No treatment records in this range.")
    if not mds:
        sec["missing"].append("No medication records in this range.")
    if not any(sec["dressings"]):
        sec["missing"].append("No dressing records in this range.")
    return {"start": start if start.year > 1900 else None, "end": end, "sections": sec}


# --------------------------------------------------------------------------- upcoming & overview


def upcoming(patient, wound=None, today=None, days=60):
    today = today or _today()
    horizon = today + timedelta(days=days)
    items = []
    for t in treatments_for(patient, wound):
        if t.review_date and today <= t.review_date <= horizon and not t.completed_on:
            items.append({"date": t.review_date, "kind": "review", "title": f"Review: {t.name}", "wound": t.wound.label,
                          "source": ("treatment", t.id)})
        if t.expected_end and today <= t.expected_end <= horizon and not t.completed_on:
            items.append({"date": t.expected_end, "kind": "treatment", "title": f"Expected end: {t.name}", "wound": t.wound.label,
                          "source": ("treatment", t.id)})
    wounds = [wound] if wound is not None else patient.wounds
    for w in wounds:
        for p in dressing_consistency(w.treatments, today)["plans"]:
            if p["state"] in ("upcoming", "due-today", "no-record") and p["planned"] <= horizon:
                items.append({"date": p["planned"], "kind": "dressing", "wound": w.label, "source": ("dressing", p["from_id"]),
                              "title": "Planned dressing change" + (" · date passed, no record saved" if p["state"] == "no-record" else ""),
                              "overdue": p["state"] == "no-record"})
    for m in meds_for(patient, wound):
        if m.end_date and today <= m.end_date <= horizon:
            items.append({"date": m.end_date, "kind": "medication", "title": f"Medication end date: {m.name}",
                          "wound": m.wound.label if m.wound else "", "source": ("medication", m.id)})
    for r in reminders_for(patient, wound, include_done=False):
        if r.due_on <= horizon:
            items.append({"date": r.due_on, "kind": "reminder", "title": r.title, "wound": r.wound.label if r.wound else "",
                          "reminder": r, "overdue": r.due_on < today})
    return sorted(items, key=lambda i: i["date"])


def overview(patient, wound=None, today=None):
    today = today or _today()
    trs = treatments_for(patient, wound)
    mds = meds_for(patient, wound)
    ds = dressings_for(patient, wound)
    ups = upcoming(patient, wound, today)
    return {
        "n_treatments": len(trs), "n_active": sum(1 for t in trs if t.status(today)[0] == "active"),
        "n_scheduled": sum(1 for t in trs if t.status(today)[0] == "scheduled"),
        "n_meds": len(mds), "n_meds_active": sum(1 for m in mds if m.status(today)[0] in ("active", "open")),
        "n_dressings": len(ds), "last_dressing": ds[0] if ds else None,
        "n_reviews": sum(1 for t in trs if t.review_date and t.review_date >= today and not t.completed_on),
        "next_review": min((t.review_date for t in trs if t.review_date and t.review_date >= today and not t.completed_on), default=None),
        "recent_treatments": trs[:4], "recent_dressings": ds[:4],
        "current_meds": [m for m in mds if m.status(today)[0] in ("active", "open", "scheduled")][:5],
        "upcoming": ups[:6],
    }


# --------------------------------------------------------------------------- page renderers (used by portal views)


def render_tracker(patient):
    today = _today()
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "overview"
    wid = request.args.get("wound")
    wound = None
    if patient and patient.wounds and wid and wid != "all":
        wound = next((w for w in patient.wounds if str(w.id) == wid), None)
        if wound is None:
            abort(404)
    ctx = dict(patient=patient, tab=tab, wound=wound, today=today, categories=TREATMENT_CATEGORIES, routes=MED_ROUTES,
               events=DRESSING_EVENTS, kinds=TIMELINE_KINDS, plan_labels=PLAN_LABELS, caveat=CAVEAT, sources=SOURCES,
               reminder_kinds=REMINDER_KINDS, med_categories=MED_CATEGORIES, adherence=MED_ADHERENCE,
               stop_reasons=MED_STOP_REASONS)
    if not patient or not patient.wounds:
        return render_template("portal/treatments.html", **ctx)
    f_start, f_end = _d(request.args.get("from")), _d(request.args.get("to"))
    f_start, f_end = (f_start or None), (f_end or None)
    q = (request.args.get("q") or "").strip().lower()
    status = request.args.get("status") or ""
    ctx.update(f_start=f_start, f_end=f_end, q=q, status=status, ov=overview(patient, wound, today))
    if tab == "treatments":
        rows = treatments_for(patient, wound, include_archived=status == "archived")
        rows = [t for t in rows if (not status or t.status(today)[0] == status)
                and (not f_start or t.end_for_period(today) >= f_start) and (not f_end or t.start_date <= f_end)
                and (not q or q in (t.name + " " + (t.description or "") + " " + (t.clinician or "")).lower())]
        ctx["rows"] = rows
    elif tab == "medications":
        from . import demo_rx

        from .settings import demo_mode_on

        ctx["demo_mode"] = demo_mode_on(patient)
        ctx["demos"] = [(d, demo_rx.demo_json(d)) for d in demo_rx.demos_for(patient, wound)] if ctx["demo_mode"] else []
        ctx["demo_label"], ctx["demo_purpose"], ctx["demo_note"] = demo_rx.DEMO_LABEL, demo_rx.DEMO_PURPOSE, demo_rx.DEMO_NOTE
        rows = meds_for(patient, wound, include_archived=status == "archived")
        rows = [m for m in rows if (not status or m.status(today)[0] == status or (status == "current" and m.status(today)[0] in ("active", "open")))
                and (not q or q in (m.name + " " + (m.instructions or "") + " " + (m.prescriber or "")).lower())
                and (not f_start or (m.end_date or today) >= f_start) and (not f_end or (m.start_date or date.min) <= f_end)]
        ctx["rows"] = rows
    elif tab == "dressings":
        rows = dressings_for(patient, wound, include_archived=status == "archived")
        if status == "archived":
            rows = [t for t in rows if t.archived]
        rows = [t for t in rows if (not f_start or t.applied_on >= f_start) and (not f_end or t.applied_on <= f_end)
                and (not q or q in " ".join(filter(None, (t.dressing_type, t.product, t.notes, t.performed_by, t.observations))).lower())]
        ctx["rows"] = rows
        ctx["consistency"] = {w.id: dressing_consistency(w.treatments, today) for w in ([wound] if wound else patient.wounds)}
    elif tab == "timeline":
        kinds = [k for k in request.args.getlist("kind") if k in TIMELINE_KINDS]
        ctx["kinds_on"] = kinds
        ctx["tl_events"] = timeline(patient, wound, f_start, f_end, kinds or None, today)
    elif tab == "correlation":
        cw = wound or next((w for w in patient.wounds if w.status == "active"), patient.wounds[0])
        ctx["cwound"] = cw
        ctx["chart"] = chart_data(patient, cw, today)
        ctx["trend"] = latest_trend(cw)
    elif tab == "summary":
        ctx["summary"] = smart_summary(patient, wound, f_start, f_end, today)
    return render_template("portal/treatments.html", **ctx)


def render_reminders(patient):
    """The Care Reminders panel (app/reminders.py builds it; the record dates below feed "Dates from your records")."""
    from .reminders import render_panel

    return render_panel(patient, upcoming(patient, None, _today()) if patient and patient.wounds else [])


# --------------------------------------------------------------------------- treatments: write


def _treatment_fields(patient, t=None):
    errors = []
    name = _txt("name", 160)
    if not name:
        errors.append("Enter the treatment name.")
    cat = request.form.get("category")
    if cat not in TREATMENT_CATEGORIES:
        errors.append("Choose a treatment category.")
    w = _wound_of(patient, request.form.get("wound_id", type=int))
    if w is False:
        errors.append("Choose the wound this treatment is for.")
    vals = {k: _d(request.form.get(k)) for k in ("start_date", "expected_end", "completed_on", "review_date")}
    if not vals["start_date"]:
        errors.append("Enter a valid start date.")
    for k, label in (("expected_end", "expected end date"), ("completed_on", "completion date"), ("review_date", "review date")):
        if vals[k] is False:
            errors.append(f"The {label} is not a valid date.")
    if vals["start_date"]:
        if vals["expected_end"] and vals["expected_end"] < vals["start_date"]:
            errors.append("The expected end date can't be before the start date.")
        if vals["completed_on"] and vals["completed_on"] < vals["start_date"]:
            errors.append("The completion date can't be before the start date.")
    if vals["completed_on"] and vals["completed_on"] > _today():
        errors.append("The completion date can't be in the future.")
    return errors, dict(name=name, category=cat, wound_id=w.id if w else None, description=_txt("description", 2000),
                        clinician=_txt("clinician", 120), notes=_txt("notes", 2000), frequency=_txt("frequency", 80),
                        instructions=_txt("instructions", 2000),
                        **{k: (v or None) for k, v in vals.items()})


@bp.post("/treatments")
@login_required
def treatment_add():
    p = _patient()
    errors, f = _treatment_fields(p)
    if errors:
        flash(" ".join(errors), "error")
        return _back("treatments")
    dup = _duplicate_treatment(p, f)
    if dup is not None:
        flash(f"“{dup.name}” starting {_fmt(dup.start_date)} is already saved for this wound, so it wasn't added again.", "info")
        return _back("treatments", None, f"#tr-{dup.id}")
    t = Treatment(patient_id=p.id, created_by=current_user.id, **f)
    db.session.add(t)
    db.session.flush()
    _log(p, "treatment", t.id, "created", f"Treatment added: {t.name}", t.wound_id)
    db.session.commit()
    flash(f"Treatment “{t.name}” saved.", "success")
    return _back("treatments", None, f"#tr-{t.id}")


@bp.post("/treatments/<int:tid>")
@login_required
def treatment_edit(tid):
    p = _patient()
    t = _own(Treatment, tid, p)
    errors, f = _treatment_fields(p, t)
    if errors:
        flash(" ".join(errors), "error")
        return _back("treatments")
    changed = [k for k, v in f.items() if getattr(t, k) != v]
    for k, v in f.items():
        setattr(t, k, v)
    if changed:
        t.updated_at = datetime.now()
        action = "completed" if changed == ["completed_on"] and t.completed_on else "updated"
        schedule = action == "updated" and any(k in changed for k in ("start_date", "expected_end", "review_date"))
        _log(p, "treatment", t.id, action, f"Treatment updated: {t.name}", t.wound_id,
             notify_as="schedule" if schedule else None)
    db.session.commit()
    flash("Treatment updated." if changed else "No changes to save.", "success")
    return _back("treatments", None, f"#tr-{t.id}")


@bp.post("/treatments/<int:tid>/complete")
@login_required
def treatment_complete(tid):
    p = _patient()
    t = _own(Treatment, tid, p)
    when = _d(request.form.get("completed_on")) or _today()
    if when is False or when > _today() or when < t.start_date:
        flash("Enter a completion date between the start date and today.", "error")
        return _back("treatments")
    t.completed_on, t.updated_at = when, datetime.now()
    _log(p, "treatment", t.id, "completed", f"Treatment completed: {t.name}", t.wound_id)
    db.session.commit()
    flash(f"“{t.name}” marked as completed on {_fmt(when)}.", "success")
    return _back("treatments", None, f"#tr-{t.id}")


def _archive(model, rid, kind, archived, tab):
    p = _patient()
    r = _own(model, rid, p)
    r.archived, r.updated_at = archived, datetime.now()
    name = getattr(r, "name", None) or getattr(r, "event_label", "record")
    wid = getattr(r, "wound_id", None)
    _log(p, kind, r.id, "archived" if archived else "restored",
         f"{kind.capitalize()} {'archived' if archived else 'restored'}: {name}", wid)
    db.session.commit()
    flash(f"{kind.capitalize()} record {'archived. It is kept in your history and can be restored.' if archived else 'restored.'}",
          "success")
    return _back(tab)


@bp.post("/treatments/<int:tid>/archive")
@login_required
def treatment_archive(tid):
    return _archive(Treatment, tid, "treatment", request.form.get("restore") != "1", "treatments")


# --------------------------------------------------------------------------- medications: write


def _med_fields(patient):
    errors = []
    name = _txt("name", 120)
    if not name:
        errors.append("Enter the medication name as written on the prescription.")
    w = _wound_of(patient, request.form.get("wound_id", type=int), required=False)
    s, e = _d(request.form.get("start_date")), _d(request.form.get("end_date"))
    if s is False or e is False:
        errors.append("Enter dates as valid calendar dates.")
    if s and e and e < s:
        errors.append("The end date can't be before the start date.")
    route = request.form.get("route") or None
    if route and route not in MED_ROUTES:
        errors.append("Choose a route from the list.")
    category = request.form.get("category") or None
    if category and category not in MED_CATEGORIES:
        errors.append("Choose a medicine type from the list.")
    adherence = request.form.get("adherence") or None
    if adherence and adherence not in MED_ADHERENCE:
        errors.append("Choose how you are taking it from the list.")
    return errors, dict(name=name, dosage=_txt("dosage", 80), frequency=_txt("frequency", 80), route=route,
                        category=category, adherence=adherence,
                        start_date=s or None, end_date=e or None, prescriber=_txt("prescriber", 120),
                        instructions=_txt("instructions", 2000), notes=_txt("notes", 2000), wound_id=w.id if w else None)


@bp.post("/medications")
@login_required
def med_add():
    p = _patient()
    errors, f = _med_fields(p)
    if errors:
        flash(" ".join(errors), "error")
        return _back("medications")
    dup = _duplicate_med(p, f)
    if dup is not None:
        flash(f"{dup.name} with these details is already in your records, so it wasn't added again.", "info")
        return _back("medications", None, f"#med-{dup.id}")
    m = Medication(patient_id=p.id, source="patient", verified_by=None, updated_at=datetime.now(), **f)
    db.session.add(m)
    db.session.flush()
    _log(p, "medication", m.id, "created", f"Medication added: {m.name}", m.wound_id)
    db.session.commit()
    flash(f"{m.name} saved as a patient-entered medication record.", "success")
    return _back("medications", None, f"#med-{m.id}")


@bp.post("/medications/<int:mid>")
@login_required
def med_edit(mid):
    p = _patient()
    m = _own(Medication, mid, p)
    if m.verified:
        flash("This prescription was recorded by a clinician and can only be changed by them.", "error")
        return _back("medications")
    errors, f = _med_fields(p)
    if errors:
        flash(" ".join(errors), "error")
        return _back("medications")
    changed = [k for k, v in f.items() if getattr(m, k) != v]
    for k, v in f.items():
        setattr(m, k, v)
    if not m.end_date:
        m.stop_reason = None  # no end date, so it hasn't ended for any reason
    if changed:
        m.updated_at = datetime.now()
        _log(p, "medication", m.id, "updated", f"Medication updated: {m.name}", m.wound_id)
    db.session.commit()
    flash("Medication record updated." if changed else "No changes to save.", "success")
    return _back("medications", None, f"#med-{m.id}")


@bp.post("/medications/<int:mid>/stop")
@login_required
def med_stop(mid):
    p = _patient()
    m = _own(Medication, mid, p)
    if m.verified:
        flash("This prescription was recorded by a clinician and can only be changed by them.", "error")
        return _back("medications")
    when = _d(request.form.get("end_date")) or _today()
    if when is False or (m.start_date and when < m.start_date):
        flash("Enter an end date on or after the start date.", "error")
        return _back("medications")
    reason = request.form.get("reason") or "completed"
    if reason not in MED_STOP_REASONS:
        flash("Choose why this medicine ended.", "error")
        return _back("medications")
    m.end_date, m.stop_reason, m.updated_at = when, reason, datetime.now()
    _log(p, "medication", m.id, "updated",
         f"Medication {'stopped early' if reason == 'discontinued' else 'end date saved'}: {m.name}", m.wound_id)
    db.session.commit()
    flash(f"End date {_fmt(when)} saved for {m.name} ({MED_STOP_REASONS[reason].lower()}).", "success")
    return _back("medications", None, f"#med-{m.id}")


@bp.post("/medications/<int:mid>/archive")
@login_required
def med_archive(mid):
    p = _patient()
    if _own(Medication, mid, p).verified:
        flash("This prescription was recorded by a clinician and can only be changed by them.", "error")
        return _back("medications")
    return _archive(Medication, mid, "medication", request.form.get("restore") != "1", "medications")


# --------------------------------------------------------------------------- demo prescription (synthetic sample)


@bp.post("/demo-prescription")
@login_required
def demo_add():
    from . import demo_rx

    from .settings import demo_mode_on

    p = _patient()
    w = _wound_of(p, request.form.get("wound_id", type=int), required=False)
    if not demo_mode_on(p):
        flash("Demo prescriptions can only be added in Demo Mode (Settings › Privacy).", "info")
        return _back("medications", w.id if w else None)
    existing = [d for d in demo_rx.demos_for(p) if d.wound_id == (w.id if w else None)]
    if existing:
        flash("A demo prescription is already shown for this wound, so it wasn't added again.", "info")
        return _back("medications", w.id if w else None, "#demo-rx")
    demo_rx.add(p, w, current_user.id)
    db.session.commit()
    flash(f"Demo prescription added ({demo_rx.DEMO_LABEL}). It is sample data only and is kept apart from your "
          "real medication records.", "success")
    return _back("medications", w.id if w else None, "#demo-rx")


@bp.post("/demo-prescription/<int:did>/remove")
@login_required
def demo_remove(did):
    from .models import DemoPrescription

    p = _patient()
    d = _own(DemoPrescription, did, p)
    wid = d.wound_id
    db.session.delete(d)
    db.session.commit()
    flash("Demo prescription removed. Your real medication records were not changed. Reports you already "
          "generated keep the content they were created with.", "success")
    return _back("medications", wid, "#demo-rx")


# --------------------------------------------------------------------------- dressings: write


def _dressing_fields(patient):
    errors = []
    w = _wound_of(patient, request.form.get("wound_id", type=int))
    if w is False:
        errors.append("Choose the wound this dressing is for.")
    when, nxt = _d(request.form.get("applied_on")), _d(request.form.get("next_due"))
    if not when:
        errors.append("Enter the date of the dressing change.")
    elif when > _today():
        errors.append("A dressing record can't be dated in the future. Save a next dressing date instead.")
    if nxt is False:
        errors.append("The next dressing date is not a valid date.")
    elif nxt and when and nxt <= when:
        errors.append("The next dressing date must be after this dressing date.")
    event = request.form.get("event") or "change"
    if event not in DRESSING_EVENTS:
        errors.append("Choose what was done.")
    return errors, dict(wound_id=w.id if w else None, applied_on=when or None, next_due=nxt or None, event=event,
                        dressing_type=_txt("dressing_type", 120), performed_by=_txt("performed_by", 120),
                        observations=_txt("observations", 2000), notes=_txt("notes", 2000))


@bp.post("/dressings")
@login_required
def dressing_add():
    p = _patient()
    errors, f = _dressing_fields(p)
    if errors:
        flash(" ".join(errors), "error")
        return _back("dressings")
    dup = _duplicate_dressing(f)
    if dup is not None:
        flash(f"A {dup.event_label.lower()} on {_fmt(dup.applied_on)} with these details is already saved, so it wasn't added again.", "info")
        return _back("dressings", None, f"#dr-{dup.id}")
    t = ScaffoldTreatment(created_by=current_user.id, updated_at=datetime.now(), **f)
    db.session.add(t)
    db.session.flush()
    _log(p, "dressing", t.id, "created", f"Dressing recorded: {t.event_label} on {_fmt(t.applied_on)}", t.wound_id)
    db.session.commit()
    flash(f"Dressing record for {_fmt(t.applied_on)} saved.", "success")
    return _back("dressings", None, f"#dr-{t.id}")


@bp.post("/dressings/<int:did>")
@login_required
def dressing_edit(did):
    p = _patient()
    t = _own(ScaffoldTreatment, did, p)
    errors, f = _dressing_fields(p)
    if errors:
        flash(" ".join(errors), "error")
        return _back("dressings")
    changed = [k for k, v in f.items() if getattr(t, k) != v]
    for k, v in f.items():
        setattr(t, k, v)
    if "next_due" in changed:
        t.next_status = None
    if changed:
        t.updated_at = datetime.now()
        _log(p, "dressing", t.id, "updated", f"Dressing record updated: {t.event_label} on {_fmt(t.applied_on)}", t.wound_id)
    db.session.commit()
    flash("Dressing record updated." if changed else "No changes to save.", "success")
    return _back("dressings", None, f"#dr-{t.id}")


@bp.post("/dressings/<int:did>/missed")
@login_required
def dressing_missed(did):
    """The patient confirms (or un-confirms) that the planned next change after this dressing was missed."""
    p = _patient()
    t = _own(ScaffoldTreatment, did, p)
    undo = request.form.get("undo") == "1"
    if not t.next_due or (t.next_due > _today() and not undo):
        flash("Only a planned dressing date that has passed can be marked as missed.", "error")
        return _back("dressings")
    t.next_status, t.updated_at = (None if undo else "missed"), datetime.now()
    _log(p, "dressing", t.id, "updated", f"Planned dressing on {_fmt(t.next_due)} {'un-marked' if undo else 'confirmed missed'}",
         t.wound_id)
    db.session.commit()
    flash("Marked as missed." if not undo else "Missed mark removed.", "success")
    return _back("dressings")


@bp.post("/dressings/<int:did>/archive")
@login_required
def dressing_archive(did):
    return _archive(ScaffoldTreatment, did, "dressing", request.form.get("restore") != "1", "dressings")


# --------------------------------------------------------------------------- care reminders


@bp.post("/reminders")
@login_required
def reminder_add():
    """Create a Care Reminder, either typed in or from a saved date (review date, next dressing, medication)."""
    from werkzeug.datastructures import MultiDict

    from .reminders import create_from_form, now_for, read_fields

    p = _patient()
    src_kind, src_id = request.form.get("source_kind") or None, request.form.get("source_id", type=int)
    form = MultiDict(request.form)
    title, due = _txt("title", 160), _d(request.form.get("due_on"))
    if src_kind == "treatment" and src_id:
        t = _own(Treatment, src_id, p)
        _set(form, {"due_on": (due or t.review_date or "") and str(due or t.review_date), "wound_id": str(t.wound_id),
                     "kind": "general" if request.form.get("plain") else "review",
                     "title": title or f"Treatment review: {t.name}"})
    elif src_kind == "dressing" and src_id:
        t = _own(ScaffoldTreatment, src_id, p)
        _set(form, {"due_on": (due or t.next_due or "") and str(due or t.next_due), "wound_id": str(t.wound_id),
                     "kind": "dressing", "title": title or f"Dressing change ({t.wound.label})"})
    elif src_kind == "medication" and src_id:
        m = _own(Medication, src_id, p)
        _set(form, {"wound_id": str(m.wound_id or ""), "kind": "medication",
                     "title": title or f"{m.name}{(' · ' + m.dosage) if m.dosage else ''}"})
    elif src_kind:
        abort(400)
    if not src_kind:
        src_id = None
    if src_kind and "source" not in request.form:
        form["source"] = "care_team"  # the date comes from a record the patient saved from their care team
    f, err = read_fields(form, p)
    if err:
        flash("A reminder needs a title and a valid date." if err in ("Give the reminder a title.", "Choose a valid date.") else err, "error")
        return _back_reminder()
    dup = CareReminder.query.filter_by(patient_id=p.id, source_kind=src_kind, source_id=src_id, due_on=f["due_on"],
                                       done_at=None, archived=False, title=f["title"], repeat=f["repeat"]).filter(
        db.or_(CareReminder.status.is_(None), CareReminder.status != "cancelled")).first()
    if dup:
        flash("That reminder already exists in Care Reminders.", "info")
        return _back_reminder()
    r = create_from_form(p, now_for(p), f, src_kind, src_id)
    db.session.commit()
    flash(f"Reminder added to Care Reminders{' from ' + _fmt(r.due_on) + ' (' + r.repeat_label.lower() + ')' if r.repeats else ' for ' + _fmt(r.due_on)}.", "success")
    return _back_reminder()


def _set(form, values):
    for k, v in values.items():
        form[k] = v  # replaces (MultiDict.update would append)


def _back_reminder():
    nxt = request.form.get("next")
    if nxt and nxt.startswith("/my/") and "//" not in nxt:
        return redirect(nxt)
    return redirect(url_for("portal.reminders"))


@bp.post("/reminders/<int:rid>/done")
@login_required
def reminder_done(rid):
    p = _patient()
    r = _own(CareReminder, rid, p)
    if r.repeats:  # repeating reminders are confirmed per activity in the Care Reminders panel
        flash("Mark each activity of a repeating reminder as done in Care Reminders.", "info")
        return _back_reminder()
    r.done_at = None if request.form.get("undo") == "1" else datetime.now()
    r.updated_at = datetime.now()
    db.session.commit()
    flash("Reminder marked as done." if r.done_at else "Reminder moved back to upcoming.", "success")
    return _back_reminder()


@bp.post("/reminders/<int:rid>/snooze")
@login_required
def reminder_snooze(rid):
    """Hide this reminder's in-app alert for a while. The reminder and its due date stay as they are."""
    p = _patient()
    r = _own(CareReminder, rid, p)
    if r.repeats:
        flash("Snooze an activity of a repeating reminder in Care Reminders.", "info")
        return _back_reminder()
    choice, now = request.form.get("for"), datetime.now()
    if choice == "1h":
        r.snoozed_until, msg = now + timedelta(hours=1), "Alert snoozed for 1 hour."
    elif choice == "tomorrow":
        r.snoozed_until, msg = datetime.combine(now.date() + timedelta(days=1), datetime.min.time()), "Alert snoozed until tomorrow."
    elif choice == "clear":
        r.snoozed_until, msg = None, "Snooze removed."
    else:
        abort(400)
    r.updated_at = now
    db.session.commit()
    flash(msg, "success")
    return _back_reminder()


@bp.post("/reminders/<int:rid>/delete")
@login_required
def reminder_delete(rid):
    p = _patient()
    r = _own(CareReminder, rid, p)
    db.session.delete(r)
    db.session.commit()
    flash("Reminder deleted.", "success")
    return _back_reminder()


# --------------------------------------------------------------------------- JSON


@bp.get("/api/period")
@login_required
def api_period():
    """Observation for any date range of one of the patient's own wounds (period comparison)."""
    p = _patient()
    w = _wound_of(p, request.args.get("wound", type=int))
    if not w:
        return jsonify(error="Choose a wound."), 400
    s, e = _d(request.args.get("start")), _d(request.args.get("end"))
    if not s or not e or e < s:
        return jsonify(error="Choose a valid start and end date."), 400
    out = period(w, s, e, request.args.get("label") or "Selected period")
    out["caveat"] = CAVEAT
    return jsonify(out)
