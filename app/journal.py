"""Daily Wound Journal (Patient Wound Journey): daily check-ins, voice journal, photo diary, journey timeline,
patient experience trends and a shareable summary.

Rules this module keeps:
- Everything in a journal entry is patient-reported. It is never shown as an AI finding or a clinical assessment.
- Entries belong to the signed-in patient; a wound or photo from a form is accepted only if it is theirs.
- A day without an entry is "no entry", never "no symptoms" and never pain 0.
- Photos are links to existing wound photos (no copies). Their AI analysis stays on the photo's own page.
- Audio is stored only when the patient records it themselves and ticks the consent box.
- Trend wording describes what was written; it never says the wound is healing, worsening or infected.
"""
import os
import uuid
from datetime import date, datetime, timedelta

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user, login_required

from . import db
from .models import (JOURNAL_CHANGES, JOURNAL_DISCOMFORT, JOURNAL_FEELINGS, JOURNAL_LANGS, JOURNAL_REFLECTIONS,
                     JOURNAL_STATES, CareReminder, JournalEntry, JournalPhoto, Patient, ScaffoldTreatment, Scan,
                     Treatment, Wound)
from .family import active_patient

bp = Blueprint("journal", __name__, url_prefix="/my/journal")

TABS = ("overview", "journey", "trends", "review")
TREND_ITEMS = [("redness", "Redness"), ("swelling", "Swelling"), ("discharge", "Discharge"), ("itching", "Itching"),
               ("tenderness", "Tenderness"), ("odour", "Unusual odour"), ("bleeding", "Bleeding"), ("colour", "Wound colour"),
               ("appearance", "Wound appearance"), ("skin", "Surrounding skin")]
AUDIO_TYPES = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/wav": "wav",
               "audio/x-wav": "wav", "audio/aac": "aac"}
AUDIO_MAX = 10 * 1024 * 1024
CARE_NOTE = ("You noted {items}. These notes are your own observations, not a medical assessment. If you are worried, "
             "or if this continues or gets worse, please contact your doctor or nurse for an assessment.")
PROMPTS = ["How did you feel today?", "Did you notice anything different?", "Was there anything uncomfortable today?",
           "Is there anything you want your doctor to know?"]


# --------------------------------------------------------------------------- helpers


def _today():
    return date.today()


def _fmt(d):
    return d.strftime("%d %b %Y") if d else "—"


def _d(v):
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return False


def _txt(name, n=4000):
    return (request.form.get(name) or "").strip()[:n] or None


def _patient():
    if current_user.role != "patient":
        abort(403)
    p = active_patient()
    if p is None:
        abort(404)
    return p


def _own_entry(eid, patient):
    e = db.session.get(JournalEntry, eid)
    if e is None or e.patient_id != patient.id or e.wound.patient_id != patient.id:
        abort(404)
    return e


def _own_wound(patient, wid):
    w = db.session.get(Wound, wid) if wid else None
    if w is None or w.patient_id != patient.id:
        abort(404)
    return w


def _audio_dir():
    return os.path.join(current_app.config["UPLOAD_FOLDER"], "journal_audio")


def _remove_audio(rel):
    if not rel:
        return
    try:
        os.remove(os.path.join(current_app.config["UPLOAD_FOLDER"], rel))
    except OSError:
        current_app.logger.warning("Could not remove journal audio %s", rel)


# --------------------------------------------------------------------------- queries


def entries_for(patient, wound=None, drafts=True, start=None, end=None, q="", symptom=""):
    qry = JournalEntry.query.filter_by(patient_id=patient.id)
    if wound is not None:
        qry = qry.filter_by(wound_id=wound.id)
    if not drafts:
        qry = qry.filter_by(status="submitted")
    if start:
        qry = qry.filter(JournalEntry.entry_date >= start)
    if end:
        qry = qry.filter(JournalEntry.entry_date <= end)
    rows = qry.all()
    if q:
        ql = q.lower()
        fields = ("title", "observation", "pain_desc", "felt_today", "changes_since", "concerns", "doctor_questions", "notes")
        rows = [e for e in rows if any(ql in (getattr(e, f) or "").lower() for f in fields)
                or any(ql in (p.note or "").lower() for p in e.photos)]
    if symptom == "pain":
        rows = [e for e in rows if e.pain is not None]
    elif symptom == "concerns":
        rows = [e for e in rows if e.concerns or e.doctor_questions]
    elif symptom == "voice":
        rows = [e for e in rows if e.voice_used or e.audio_path]
    elif symptom == "photos":
        rows = [e for e in rows if e.photos]
    elif symptom:
        rows = [e for e in rows if getattr(e, symptom, None) in ("present", "increased")]
    return sorted(rows, key=lambda e: (e.when, e.id), reverse=True)


def streak(entries, today=None):
    """Consecutive days (ending today, or yesterday if there is no entry yet today) with a submitted entry."""
    today = today or _today()
    days = {e.entry_date for e in entries if not e.is_draft}
    d = today if today in days else today - timedelta(days=1)
    n = 0
    while d in days:
        n += 1
        d -= timedelta(days=1)
    return n


def overview(patient, wound=None, today=None):
    today = today or _today()
    all_e = entries_for(patient, wound)
    sub = [e for e in all_e if not e.is_draft]
    week = [e for e in sub if e.entry_date >= today - timedelta(days=6)]
    photos = [(e, p) for e in sub for p in e.photos]
    wounds = [wound] if wound is not None else list(patient.wounds)
    today_by_wound = [(w, [e for e in sub if e.wound_id == w.id and e.entry_date == today]) for w in wounds]
    from .reminders import needs_attention, now_for, occurrences

    now = now_for(patient)
    window = occurrences(patient, today - timedelta(days=30), today + timedelta(days=14))
    seen, rem = set(), []
    for o in needs_attention(window, now) + [o for o in window if o.on >= today and o.state(now) in ("today", "due", "upcoming", "snoozed")]:
        if o.ident not in seen:
            seen.add(o.ident)
            rem.append(o)
    rem = rem[:5]
    return {
        "n_entries": len(sub), "n_drafts": len(all_e) - len(sub), "streak": streak(sub, today),
        "n_recent_obs": sum(len(e.reported) + (1 if e.observation else 0) for e in week), "n_week": len(week),
        "n_photos": len(photos), "last": sub[0] if sub else None,
        "today": today_by_wound, "recent": all_e[:5], "drafts": [e for e in all_e if e.is_draft][:3],
        "recent_obs": [e for e in sub if e.observation or e.reported][:4],
        "photos": sorted(photos, key=lambda x: x[1].scan.taken_at, reverse=True)[:6],
        "reminders": rem, "rem_now": now,
    }


# --------------------------------------------------------------------------- journey timeline


def journey(patient, wound=None, start=None, end=None, q="", symptom="", context=True):
    """Journal entries (newest first) with Treatment Tracker events as context references."""
    items = [{"kind": "entry", "at": e.when, "entry": e} for e in entries_for(patient, wound, True, start, end, q, symptom)]
    if context and not q and not symptom:
        wounds = {w.id: w for w in ([wound] if wound is not None else patient.wounds)}
        inr = lambda d: (not start or d >= start) and (not end or d <= end)
        for t in Treatment.query.filter(Treatment.patient_id == patient.id, Treatment.archived.is_(False),
                                        Treatment.wound_id.in_(list(wounds) or [0])).all():
            if inr(t.start_date):
                items.append({"kind": "context", "at": datetime.combine(t.start_date, datetime.min.time()), "wound": wounds[t.wound_id],
                              "title": f"Treatment started: {t.name}", "detail": t.category_label,
                              "link": url_for("portal.treatments", tab="treatments", wound=t.wound_id) + f"#tr-{t.id}"})
            if t.completed_on and inr(t.completed_on):
                items.append({"kind": "context", "at": datetime.combine(t.completed_on, datetime.min.time()), "wound": wounds[t.wound_id],
                              "title": f"Treatment completed: {t.name}", "detail": t.category_label,
                              "link": url_for("portal.treatments", tab="treatments", wound=t.wound_id) + f"#tr-{t.id}"})
        for w in wounds.values():
            for t in w.treatments:
                if inr(t.applied_on):
                    items.append({"kind": "context", "at": datetime.combine(t.applied_on, datetime.min.time()), "wound": w,
                                  "title": t.event_label, "detail": t.dressing_type or t.product or "",
                                  "link": url_for("portal.treatments", tab="dressings", wound=w.id) + f"#dr-{t.id}"})
    items.sort(key=lambda i: (i["at"], 1 if i["kind"] == "entry" else 0), reverse=True)
    return items


# --------------------------------------------------------------------------- trends


def pain_series(entries, wound_photos=()):
    pts = [{"id": e.id, "at": e.when.isoformat(timespec="minutes"), "date": e.entry_date.isoformat(), "pain": e.pain,
            "wound": e.wound.label, "title": e.title or "", "desc": e.pain_desc or "",
            "url": url_for("journal.view", eid=e.id)} for e in sorted(entries, key=lambda e: e.when)
           if not e.is_draft and e.pain is not None]
    photos = [{"date": s.taken_at.date().isoformat(), "measured": s.measured, "url": url_for("portal.scan", scan_id=s.id)}
              for s in wound_photos]
    return {"points": pts, "photos": photos, "today": _today().isoformat()}


def symptom_history(entries):
    """Rows of symptom items x columns of submitted entries (oldest first). Unanswered cells stay empty."""
    cols = sorted([e for e in entries if not e.is_draft], key=lambda e: e.when)[-30:]
    rows = []
    for k, label in TREND_ITEMS:
        cells = [getattr(e, k) for e in cols]
        if any(cells):
            rows.append({"key": k, "label": label, "cells": cells,
                         "n_present": sum(1 for c in cells if c in ("present", "increased"))})
    disc = [e.discomfort for e in cols]
    return {"cols": cols, "rows": rows, "discomfort": disc if any(disc) else None}


def _n_entries(n):
    return f"{n} entr{'y' if n == 1 else 'ies'}"


def experience_summary(entries, start=None, end=None):
    """Plain sentences about what the patient wrote. Never a clinical interpretation."""
    sub = sorted([e for e in entries if not e.is_draft], key=lambda e: e.when)
    rng = f" between {_fmt(start)} and {_fmt(end)}" if start and end else ""
    if not sub:
        return [f"No journal entry was recorded{rng or ' yet'}."]
    days = len({e.entry_date for e in sub})
    out = [f"{_n_entries(len(sub))} recorded{rng}, from {_fmt(sub[0].entry_date)} to {_fmt(sub[-1].entry_date)}, "
           f"on {days} different day{'s' if days != 1 else ''}."]
    pains = [e for e in sub if e.pain is not None]
    if pains:
        last3 = pains[-3:]
        vals = ", ".join(str(e.pain) for e in last3)
        if len(last3) == 1:
            out.append(f"Pain was recorded in 1 entry: {vals} out of 10 ({_fmt(last3[0].entry_date)}).")
        else:
            out.append(f"Pain was recorded in {_n_entries(len(pains))}; the latest {len(last3)} recorded levels were {vals} (out of 10).")
        if len(sub) > len(pains):
            k = len(sub) - len(pains)
            out.append(f"{_n_entries(k)} did not record a pain level; {'it is' if k == 1 else 'these are'} not counted as zero.")
    else:
        out.append("No pain level was recorded in these entries.")
    for k, label in TREND_ITEMS:
        pres = [e for e in sub if getattr(e, k) in ("present", "increased")]
        if pres:
            out.append(f"{label} was reported in {_n_entries(len(pres))} (latest {_fmt(pres[-1].entry_date)}).")
    last = sub[-1]
    more = [label.lower() for k, label, s, _ in last.answered() if s == "increased"]
    less = [label.lower() for k, label, s, _ in last.answered() if s == "improved"]
    if more:
        out.append(f"In the latest entry ({_fmt(last.entry_date)}) the patient noted more {', '.join(more)} than before.")
    if less:
        out.append(f"In the latest entry ({_fmt(last.entry_date)}) the patient noted less {', '.join(less)} than before.")
    if last.discomfort:
        out.append(f"Discomfort in the latest entry: {JOURNAL_DISCOMFORT[last.discomfort].lower()}.")
    q = [e for e in sub if e.concerns or e.doctor_questions]
    if q:
        out.append(f"Concerns or questions for the doctor were written in {_n_entries(len(q))}.")
    gaps = [(b.entry_date - a.entry_date).days - 1 for a, b in zip(sub, sub[1:]) if (b.entry_date - a.entry_date).days > 1]
    if gaps:
        out.append(f"There {'is 1 gap' if len(gaps) == 1 else f'are {len(gaps)} gaps'} with no entries (longest {max(gaps)} "
                   f"day{'s' if max(gaps) != 1 else ''}). Days without an entry are not treated as days without symptoms.")
    return out


# --------------------------------------------------------------------------- page renderers


def _filters():
    s, e = _d(request.args.get("from")), _d(request.args.get("to"))
    return (s or None), (e or None), (request.args.get("q") or "").strip()[:100], request.args.get("symptom") or ""


def render_journal(patient):
    today = _today()
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "overview"
    wound = None
    wid = request.args.get("wound")
    if patient and patient.wounds and wid and wid != "all":
        wound = next((w for w in patient.wounds if str(w.id) == wid), None)
        if wound is None:
            abort(404)
    ctx = dict(patient=patient, tab=tab, wound=wound, today=today, states=JOURNAL_STATES, changes=JOURNAL_CHANGES,
               feelings=JOURNAL_FEELINGS, discomfort=JOURNAL_DISCOMFORT, trend_items=TREND_ITEMS,
               timedelta=timedelta)
    if not patient or not patient.wounds:
        return render_template("portal/journal.html", **ctx)
    start, end, q, symptom = _filters()
    ctx.update(f_start=start, f_end=end, q=q, symptom=symptom, ov=overview(patient, wound, today))
    if tab == "journey":
        ctx["items"] = journey(patient, wound, start, end, q, symptom)
    elif tab in ("trends", "review"):
        if tab == "review" and not start and not end:
            start = today - timedelta(days=29)
            ctx["f_start"] = start
        es = entries_for(patient, wound, drafts=False, start=start, end=end)
        ctx["entries"] = es
        ctx["summary"] = experience_summary(es, start, end or (today if start else None))
        ctx["history"] = symptom_history(es)
        scans = [s for w in ([wound] if wound else patient.wounds) for s in w.scans
                 if (not start or s.taken_at.date() >= start) and (not end or s.taken_at.date() <= end)]
        ctx["series"] = pain_series(es, scans)
        if tab == "review":
            ctx["concerns"] = [e for e in es if e.concerns or e.doctor_questions or e.concerning]
            ctx["clinician"] = [r for w in ([wound] if wound else patient.wounds) for r in w.reports
                                if r.review_status == "reviewed"]
    return render_template("portal/journal.html", **ctx)


@bp.get("/summary.pdf")
@login_required
def summary_pdf():
    """Download the "Share with my doctor" summary as a PDF (same period and wound filter as the page)."""
    from flask import make_response

    from .journal_pdf import build_journal_pdf

    p = _patient()
    today = _today()
    wound = None
    wid = request.args.get("wound")
    if wid and wid != "all":
        wound = next((w for w in p.wounds if str(w.id) == wid), None)
        if wound is None:
            abort(404)
    start, end, _, _ = _filters()
    if not start and not end:
        start = today - timedelta(days=29)
    es = entries_for(p, wound, drafts=False, start=start, end=end)
    scans = [s for w in ([wound] if wound else p.wounds) for s in w.scans
             if (not start or s.taken_at.date() >= start) and (not end or s.taken_at.date() <= end)]
    pdf = build_journal_pdf(
        p, wound, start, end or today, es, experience_summary(es, start, end or (today if start else None)),
        [e for e in es if e.concerns or e.doctor_questions or e.concerning],
        [r for w in ([wound] if wound else p.wounds) for r in w.reports if r.review_status == "reviewed"],
        pain_series(es, scans))
    resp = make_response(pdf)
    resp.headers["Content-Type"] = "application/pdf"
    resp.headers["Content-Disposition"] = f'attachment; filename="wound-journal-{today.isoformat()}.pdf"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


# --------------------------------------------------------------------------- entry form


def _form_ctx(patient, entry=None, wound=None):
    wound = wound or (entry.wound if entry else None)
    scans = list(wound.scans) if wound else []
    return dict(patient=patient, entry=entry, wound=wound, scans=list(reversed(scans)), states=JOURNAL_STATES,
                changes=JOURNAL_CHANGES, feelings=JOURNAL_FEELINGS, discomfort=JOURNAL_DISCOMFORT, langs=JOURNAL_LANGS,
                reflections=JOURNAL_REFLECTIONS, prompts=PROMPTS, today=_today(), now=datetime.now().strftime("%H:%M"),
                linked={p.scan_id: p for p in entry.photos} if entry else {})


@bp.get("/new")
@login_required
def new():
    p = _patient()
    if not p.wounds:
        flash("Add your wound first, then you can start your journal.", "info")
        return redirect(url_for("portal.welcome"))
    wid = request.args.get("wound", type=int)
    w = _own_wound(p, wid) if wid else next((w for w in p.wounds if w.status == "active"), p.wounds[0])
    return render_template("portal/journal_form.html", **_form_ctx(p, None, w))


@bp.get("/<int:eid>/edit")
@login_required
def edit(eid):
    p = _patient()
    e = _own_entry(eid, p)
    return render_template("portal/journal_form.html", **_form_ctx(p, e))


@bp.get("/<int:eid>")
@login_required
def view(eid):
    p = _patient()
    e = _own_entry(eid, p)
    others = entries_for(p, e.wound, drafts=False)
    idx = next((i for i, x in enumerate(others) if x.id == e.id), None)
    prev_e = others[idx + 1] if idx is not None and idx + 1 < len(others) else None
    next_e = others[idx - 1] if idx is not None and idx > 0 else None
    return render_template("portal/journal_entry.html", patient=p, wound=e.wound, entry=e, states=JOURNAL_STATES,
                           changes=JOURNAL_CHANGES, feelings=JOURNAL_FEELINGS, discomfort=JOURNAL_DISCOMFORT,
                           reflections=JOURNAL_REFLECTIONS, langs=JOURNAL_LANGS, prev_e=prev_e, next_e=next_e,
                           care_note=CARE_NOTE.format(items=", ".join(e.concerning)) if e.concerning else None)


def _apply(entry, patient, wound):
    """Copy the posted fields onto the entry. Returns a list of errors (nothing is committed here)."""
    errors = []
    d = _d(request.form.get("entry_date"))
    if not d:
        errors.append("Enter the date of this entry.")
    elif d > _today():
        errors.append("A journal entry can't be dated in the future.")
    t = (request.form.get("entry_time") or "").strip()[:5] or None
    if t and not (len(t) == 5 and t[2] == ":" and t.replace(":", "").isdigit() and int(t[:2]) < 24 and int(t[3:]) < 60):
        errors.append("Enter the time as HH:MM.")
    pain = request.form.get("pain")
    if pain in (None, "", "none"):
        pain = None
    else:
        try:
            pain = int(pain)
            if not 0 <= pain <= 10:
                raise ValueError
        except ValueError:
            errors.append("Pain must be a number from 0 to 10.")
            pain = None
    disc = request.form.get("discomfort") or None
    if disc and disc not in JOURNAL_DISCOMFORT:
        errors.append("Choose a discomfort level from the list.")
        disc = None
    for k, _ in JOURNAL_CHANGES + JOURNAL_FEELINGS:
        v = request.form.get(k) or None
        if v and v not in JOURNAL_STATES:
            errors.append("Choose an option from the list for each change.")
            v = None
        setattr(entry, k, v)
    entry.wound_id, entry.patient_id = wound.id, patient.id
    entry.entry_date, entry.entry_time = d or entry.entry_date, t
    entry.pain, entry.discomfort = pain, disc
    entry.title, entry.observation, entry.pain_desc = _txt("title", 160), _txt("observation"), _txt("pain_desc", 300)
    for k, _ in JOURNAL_REFLECTIONS:
        setattr(entry, k, _txt(k))
    if request.form.get("voice_used") == "1":
        entry.voice_used = True
        lang = request.form.get("voice_lang")
        entry.voice_lang = lang if lang in JOURNAL_LANGS else entry.voice_lang
    return errors


def _save_audio(entry, patient):
    f = request.files.get("audio")
    if not f or not f.filename:
        return None
    if request.form.get("audio_consent") != "1":
        return "The voice recording was not saved because the consent box was not ticked."
    mime = (f.mimetype or "").split(";")[0].strip().lower()
    ext = AUDIO_TYPES.get(mime)
    if not ext:
        return "That audio format can't be saved. The rest of the entry was saved."
    data = f.read(AUDIO_MAX + 1)
    if len(data) > AUDIO_MAX:
        return "The voice recording is too long to save (10 MB maximum). The rest of the entry was saved."
    if len(data) < 200:
        return "The voice recording was empty, so it was not saved."
    rel_dir = os.path.join("journal_audio", f"p{patient.id}")
    os.makedirs(os.path.join(current_app.config["UPLOAD_FOLDER"], rel_dir), exist_ok=True)
    rel = os.path.join(rel_dir, f"e{entry.id}_{uuid.uuid4().hex[:12]}.{ext}").replace("\\", "/")
    with open(os.path.join(current_app.config["UPLOAD_FOLDER"], rel), "wb") as out:
        out.write(data)
    old = entry.audio_path
    entry.audio_path, entry.audio_mime, entry.audio_consent_at = rel, mime, datetime.now()
    secs = request.form.get("audio_seconds", type=int)
    entry.audio_seconds = secs if secs and 0 < secs <= 3600 else None
    _remove_audio(old)
    return None


def _sync_photos(entry, wound):
    chosen = set(request.form.getlist("photo_ids", type=int))
    valid = {s.id for s in wound.scans}
    for sid in chosen - valid:
        s = db.session.get(Scan, sid)
        if s is None or s.wound.patient_id != entry.patient_id:
            abort(404)  # someone else's photo
        chosen.discard(sid)  # the patient's own photo of another wound (the entry's wound was changed): not linked
    for link in list(entry.photos):
        if link.scan_id not in chosen:
            entry.photos.remove(link)
    have = {p.scan_id: p for p in entry.photos}
    for sid in chosen:
        note = (request.form.get(f"photo_note_{sid}") or "").strip()[:500] or None
        if sid in have:
            have[sid].note = note
        else:
            entry.photos.append(JournalPhoto(scan_id=sid, note=note))


def _has_content(e):
    return (e.observation or e.pain is not None or e.discomfort or e.answered() or e.has_reflection or e.photos
            or e.audio_path or e.title)


def _save(entry, p):
    wound = _own_wound(p, request.form.get("wound_id", type=int))
    is_new = entry.id is None
    was_draft = entry.is_draft if not is_new else True
    errors = _apply(entry, p, wound)
    if errors:
        db.session.rollback()
        flash(" ".join(errors), "error")
        return redirect(request.referrer or url_for("journal.new", wound=wound.id))
    then_upload = request.form.get("then_upload") == "1"
    if then_upload:  # keep a saved entry saved; a new one is kept as a draft until the patient finishes it
        entry.status = "draft" if was_draft else "submitted"
    else:
        entry.status = "draft" if request.form.get("action") == "draft" else "submitted"
    if is_new:
        db.session.add(entry)
    db.session.flush()
    _sync_photos(entry, wound)
    if request.form.get("remove_audio") == "1" and entry.audio_path:
        _remove_audio(entry.audio_path)
        entry.audio_path = entry.audio_mime = entry.audio_seconds = entry.audio_consent_at = None
    audio_err = _save_audio(entry, p)
    if entry.status == "submitted" and not then_upload and not _has_content(entry):
        db.session.rollback()
        flash("Add at least one thing to your entry (for example pain, a change you noticed or a note), or save it as a draft.", "error")
        return redirect(request.referrer or url_for("journal.new", wound=wound.id))
    entry.updated_at = datetime.now()
    if entry.status == "submitted":
        from .notifications import journal_saved

        journal_saved(entry, new=is_new or was_draft)  # committed with the entry
    db.session.commit()
    if audio_err:
        flash(audio_err, "error")
    if then_upload:
        flash(("Entry saved as a draft. " if entry.is_draft else "Entry saved. ")
              + "Take or choose the photo now; it will be attached to this entry.", "info")
        return redirect(url_for("portal.upload", wound=wound.id, journal=entry.id))
    if entry.status == "draft":
        flash("Draft saved. You can finish it later.", "success")
        return redirect(url_for("journal.edit", eid=entry.id))
    flash("Journal entry saved." if is_new or was_draft else "Journal entry updated.", "success")
    return redirect(url_for("journal.view", eid=entry.id))


@bp.post("/save")
@login_required
def create():
    p = _patient()
    return _save(JournalEntry(created_at=datetime.now()), p)


@bp.post("/<int:eid>/save")
@login_required
def update(eid):
    p = _patient()
    e = _own_entry(eid, p)
    return _save(e, p)


@bp.post("/<int:eid>/delete")
@login_required
def delete(eid):
    p = _patient()
    e = _own_entry(eid, p)
    audio, wid = e.audio_path, e.wound_id
    db.session.delete(e)
    db.session.commit()
    _remove_audio(audio)
    flash("Journal entry deleted. Attached photos are kept in your photo history.", "success")
    nxt = request.form.get("next") or ""
    if nxt.startswith("/my/journal") and "//" not in nxt and "\\" not in nxt:   # back to the list it was deleted from
        return redirect(nxt.rstrip("?"))
    return redirect(url_for("portal.journal", tab="journey", wound=wid))


@bp.get("/<int:eid>/audio")
@login_required
def audio(eid):
    p = _patient()
    e = _own_entry(eid, p)
    if not e.audio_path:
        abort(404)
    folder = current_app.config["UPLOAD_FOLDER"]
    resp = send_from_directory(folder, e.audio_path, mimetype=e.audio_mime or None, conditional=True)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@bp.get("/api/entry/<int:eid>")
@login_required
def api_entry(eid):
    """Small JSON card for the pain chart's detail panel."""
    p = _patient()
    e = _own_entry(eid, p)
    return jsonify(id=e.id, date=_fmt(e.entry_date), time=e.entry_time, wound=e.wound.label, title=e.title, pain=e.pain,
                   pain_desc=e.pain_desc, observation=e.observation,
                   reported=[f"{label}: {sl}" for _, label, _, sl in e.answered()],
                   discomfort=JOURNAL_DISCOMFORT.get(e.discomfort), photos=len(e.photos), voice=bool(e.voice_used or e.audio_path),
                   url=url_for("journal.view", eid=e.id))


def attach_uploaded_photo(patient, scan, journal_id):
    """Called by the Upload Wound Photo page when it was opened from a journal entry."""
    e = db.session.get(JournalEntry, journal_id)
    if not e or e.patient_id != patient.id or e.wound_id != scan.wound_id:
        return None
    if not any(p.scan_id == scan.id for p in e.photos):
        e.photos.append(JournalPhoto(scan_id=scan.id))
        e.updated_at = datetime.now()
        db.session.commit()
    return e
