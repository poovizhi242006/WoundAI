"""Help & Support: the help centre page and persistent support requests (tickets).

Rules this module keeps:
- A support request is saved before any confirmation is shown, and gets a unique ticket ID (WS-XXXXXX).
- Only the account that submitted a request, and the support staff accounts listed in SUPPORT_STAFF_EMAILS, can see it
  or its attachment. Everyone else gets 404.
- A ticket's status changes only when a staff member changes it (or the patient closes their own request). Nothing
  replies automatically, no reply time is promised, and the AI assistant never writes in a ticket.
"""
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file,
                   url_for)
from flask_login import current_user, login_required

from . import db
from .help_content import ASK_AI_PROMPTS, CATEGORIES, FAQS, GUIDES, POPULAR_SEARCHES
from .models import SUPPORT_CATEGORIES, SUPPORT_STATUSES, Patient, SupportTicket, SupportTicketEvent
from .family import active_patient

bp = Blueprint("support", __name__, url_prefix="/my/help")
staff_bp = Blueprint("support_staff", __name__, url_prefix="/support")

REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I, easy to read out
SUBJECT_MIN, SUBJECT_MAX = 5, 120
DESC_MIN, DESC_MAX = 20, 4000
NOTE_MAX = 2000
MAX_ATTACHMENT = 5 * 1024 * 1024
DAILY_LIMIT = 10
ATTACH_TYPES = {"jpg": ("image/jpeg", b"\xff\xd8\xff"), "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
                "png": ("image/png", b"\x89PNG\r\n\x1a\n"), "pdf": ("application/pdf", b"%PDF-")}


# --------------------------------------------------------------------------- access
def is_staff(user=None):
    user = user or current_user
    if not getattr(user, "is_authenticated", False):
        return False
    allowed = current_app.config.get("SUPPORT_STAFF_EMAILS") or []
    return (user.email or "").lower() in allowed


def _own_ticket(ref):
    t = SupportTicket.query.filter_by(ref=(ref or "").upper()).first()
    if t is None or (t.user_id != current_user.id and not is_staff()):
        abort(404)
    return t


def _new_ref():
    for _ in range(20):
        ref = "WS-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(6))
        if not SupportTicket.query.filter_by(ref=ref).first():
            return ref
    raise RuntimeError("Could not create a unique ticket ID")


def _support_dir():
    d = os.path.join(current_app.config["UPLOAD_FOLDER"], "support")
    os.makedirs(d, exist_ok=True)
    return d


# --------------------------------------------------------------------------- the help page
def tickets_of(user_id):
    return SupportTicket.query.filter_by(user_id=user_id).order_by(SupportTicket.created_at.desc()).all()


def _blocks(paras):
    """Answer paragraphs -> [("p", text) | ("ul", [items])]: consecutive "- " lines become one bullet list."""
    out = []
    for t in paras:
        if t.startswith("- "):
            if out and out[-1][0] == "ul":
                out[-1][1].append(t[2:])
            else:
                out.append(("ul", [t[2:]]))
        else:
            out.append(("p", t))
    return out


def help_items():
    faqs = [dict(f, blocks=_blocks(f["a"]), search=" ".join([f["q"], *f["a"]]).lower()) for f in FAQS]
    guides = [dict(g, search=" ".join([g["title"], g["lead"], *[s for st in g["steps"] for s in st], *g["tips"]]).lower())
              for g in GUIDES]
    return faqs, guides


def render_help(patient):
    from . import ai

    cat_titles = {c["key"]: c["title"] for c in CATEGORIES}
    faqs, guides = help_items()
    return render_template(
        "portal/help.html", patient=patient, categories=CATEGORIES, faqs=faqs, guides=guides, cat_titles=cat_titles,
        faq_counts={c["key"]: sum(1 for f in FAQS if f["cat"] == c["key"]) for c in CATEGORIES},
        popular=[f for f in FAQS if f.get("popular")], popular_searches=POPULAR_SEARCHES, ask_prompts=ASK_AI_PROMPTS,
        tickets=tickets_of(current_user.id), support_categories=SUPPORT_CATEGORIES, statuses=SUPPORT_STATUSES,
        ai_ready=ai.is_configured(), limits=dict(subject=(SUBJECT_MIN, SUBJECT_MAX), desc=(DESC_MIN, DESC_MAX),
                                                 attach_mb=MAX_ATTACHMENT // (1024 * 1024)))


# --------------------------------------------------------------------------- submitting a request
def _clean_line(v, n):
    return re.sub(r"\s+", " ", (v or "")).strip()[:n + 1]


def _read_attachment(f):
    """(bytes, ext, mime, error). Accepts JPG, PNG or PDF up to 5 MB, checked by content, not only by name."""
    if not f or not f.filename:
        return None, None, None, None
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in ATTACH_TYPES:
        return None, None, None, "Attach a JPG, PNG or PDF file."
    data = f.read(MAX_ATTACHMENT + 1)
    if len(data) > MAX_ATTACHMENT:
        return None, None, None, f"The attachment is larger than {MAX_ATTACHMENT // (1024 * 1024)} MB."
    mime, magic = ATTACH_TYPES[ext]
    if not data.startswith(magic):
        return None, None, None, "That file doesn't look like a real JPG, PNG or PDF."
    if mime.startswith("image/"):  # re-encode: drops hidden metadata such as location
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None, None, None, "That image can't be read."
        ok, buf = cv2.imencode(".png" if ext == "png" else ".jpg", img)
        data = buf.tobytes() if ok else data
    return data, ("png" if ext == "png" else "pdf" if ext == "pdf" else "jpg"), mime, None


def validate(form):
    errors = {}
    cat = form.get("category") or ""
    subject = _clean_line(form.get("subject"), SUBJECT_MAX)
    desc = (form.get("description") or "").strip()
    if cat not in SUPPORT_CATEGORIES:
        errors["category"] = "Choose what the problem is about."
    if len(subject) < SUBJECT_MIN:
        errors["subject"] = f"Write a subject of at least {SUBJECT_MIN} characters."
    elif len(subject) > SUBJECT_MAX:
        errors["subject"] = f"Keep the subject under {SUBJECT_MAX} characters."
    if len(desc) < DESC_MIN:
        errors["description"] = f"Describe the problem in at least {DESC_MIN} characters, so it can be understood."
    elif len(desc) > DESC_MAX:
        errors["description"] = f"Keep the description under {DESC_MAX} characters."
    return errors, dict(category=cat, subject=subject[:SUBJECT_MAX], description=desc[:DESC_MAX])


def _ticket_json(t):
    return dict(ref=t.ref, subject=t.subject, category=t.category_label, status=t.status, status_label=t.status_label,
                created=t.created_at.strftime("%d %b %Y, %H:%M"), updated=t.updated_at.strftime("%d %b %Y, %H:%M"),
                url=url_for("support.ticket", ref=t.ref))


def _fail(errors, status=400):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, errors=errors), status
    flash(" ".join(errors.values()), "error")
    return redirect(url_for("portal.help") + "#contact")


@bp.post("/tickets")
@login_required
def create_ticket():
    if current_user.role != "patient":
        abort(403)
    errors, f = validate(request.form)
    data, ext, mime, aerr = _read_attachment(request.files.get("attachment"))
    if aerr:
        errors["attachment"] = aerr
    if errors:
        return _fail(errors)
    recent = SupportTicket.query.filter(SupportTicket.user_id == current_user.id,
                                        SupportTicket.created_at > datetime.now() - timedelta(days=1)).count()
    if recent >= DAILY_LIMIT:
        return _fail({"form": "You have sent many requests today. Please add details to an existing request instead."},
                     429)
    patient = active_patient()
    t = SupportTicket(ref=_new_ref(), user_id=current_user.id, patient_id=patient.id if patient else None,
                      name=current_user.name, email=current_user.email, status="submitted", **f)
    stored = None
    if data:
        stored = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(_support_dir(), stored), "wb") as fh:
            fh.write(data)
        name = os.path.basename(request.files["attachment"].filename)[:160]
        t.attachment_path, t.attachment_name, t.attachment_mime = stored, name, mime
    db.session.add(t)
    db.session.flush()
    db.session.add(SupportTicketEvent(ticket_id=t.id, kind="submitted", author="patient", author_id=current_user.id,
                                      status_to="submitted", body=None))
    from .notifications import account_event

    account_event(current_user, "ticket_submitted", f"Support request {t.ref} received",
                  f"Your request “{t.subject}” was saved. You can follow its status under My support requests.",
                  icon="help", url=f"/my/help/tickets/{t.ref}", action="View request", key=f"ticket:{t.id}:submitted")
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        if stored:
            try:
                os.remove(os.path.join(_support_dir(), stored))
            except OSError:
                pass
        current_app.logger.exception("Support request could not be saved")
        return _fail({"form": "Your request couldn't be saved. Nothing was sent. Please try again."}, 500)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, ticket=_ticket_json(t))
    flash(f"Your support request was saved. Ticket ID: {t.ref}.", "success")
    return redirect(url_for("support.ticket", ref=t.ref))


# --------------------------------------------------------------------------- a request and its history
@bp.get("/tickets/<ref>")
@login_required
def ticket(ref):
    t = _own_ticket(ref)
    if t.user_id != current_user.id:  # staff use the staff console
        return redirect(url_for("support_staff.view", ref=t.ref))
    patient = active_patient()
    return render_template("portal/ticket.html", patient=patient, t=t, statuses=SUPPORT_STATUSES, note_max=NOTE_MAX)


@bp.post("/tickets/<ref>/note")
@login_required
def add_note(ref):
    t = _own_ticket(ref)
    if t.user_id != current_user.id:
        abort(404)
    body = (request.form.get("body") or "").strip()
    back = redirect(url_for("support.ticket", ref=t.ref))
    if not t.is_open:
        flash("This request is closed. Send a new request if you still need help.", "error")
        return back
    if len(body) < 2 or len(body) > NOTE_MAX:
        flash(f"Write between 2 and {NOTE_MAX} characters.", "error")
        return back
    db.session.add(SupportTicketEvent(ticket_id=t.id, kind="patient_note", author="patient", author_id=current_user.id,
                                      body=body))
    t.updated_at = datetime.now()
    db.session.commit()
    flash("Your information was added to the request.", "success")
    return back


@bp.post("/tickets/<ref>/close")
@login_required
def close(ref):
    t = _own_ticket(ref)
    if t.user_id != current_user.id:
        abort(404)
    if t.is_open:
        db.session.add(SupportTicketEvent(ticket_id=t.id, kind="status", author="patient", author_id=current_user.id,
                                          status_from=t.status, status_to="closed", body="Closed by you."))
        t.status, t.updated_at = "closed", datetime.now()
        db.session.commit()
        flash("Request closed.", "success")
    return redirect(url_for("support.ticket", ref=t.ref))


@bp.get("/tickets/<ref>/attachment")
@login_required
def attachment(ref):
    t = _own_ticket(ref)
    if not t.attachment_path:
        abort(404)
    path = os.path.realpath(os.path.join(_support_dir(), t.attachment_path))
    if not path.startswith(os.path.realpath(_support_dir()) + os.sep) or not os.path.isfile(path):
        abort(404)
    resp = send_file(path, mimetype=t.attachment_mime or "application/octet-stream", as_attachment=True,
                     download_name=t.attachment_name or os.path.basename(path))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# --------------------------------------------------------------------------- support staff console
def _staff_only():
    if not current_user.is_authenticated or not is_staff():
        abort(404)


@staff_bp.get("/tickets")
@login_required
def queue():
    _staff_only()
    status = request.args.get("status") or "open"
    q = SupportTicket.query
    if status == "open":
        q = q.filter(SupportTicket.status.notin_(("resolved", "closed")))
    elif status in SUPPORT_STATUSES:
        q = q.filter_by(status=status)
    return render_template("support_staff.html", tickets=q.order_by(SupportTicket.updated_at.desc()).all(),
                           status=status, statuses=SUPPORT_STATUSES, t=None)


@staff_bp.get("/tickets/<ref>")
@login_required
def view(ref):
    _staff_only()
    t = _own_ticket(ref)
    return render_template("support_staff.html", t=t, statuses=SUPPORT_STATUSES, tickets=None, status=None)


@staff_bp.post("/tickets/<ref>")
@login_required
def update(ref):
    """A staff member changes the status and/or writes a message. The patient is notified in the app."""
    _staff_only()
    t = _own_ticket(ref)
    new = request.form.get("status") or t.status
    msg = (request.form.get("message") or "").strip()[:NOTE_MAX]
    if new not in SUPPORT_STATUSES:
        abort(400)
    if new == t.status and not msg:
        flash("Nothing to save.", "info")
        return redirect(url_for("support_staff.view", ref=t.ref))
    ev = SupportTicketEvent(ticket_id=t.id, kind="status" if new != t.status else "staff_note", author="staff",
                            author_id=current_user.id, status_from=t.status if new != t.status else None,
                            status_to=new if new != t.status else None, body=msg or None)
    db.session.add(ev)
    changed = new != t.status
    t.status, t.updated_at = new, datetime.now()
    db.session.flush()
    from .models import User
    from .notifications import account_event

    owner = db.session.get(User, t.user_id)
    label = SUPPORT_STATUSES[new]
    account_event(owner, "ticket_updated",
                  f"Support request {t.ref}: {label}" if changed else f"New message on support request {t.ref}",
                  ("The support team " + (f"changed its status to {label}" if changed else "added a message")
                   + (" and added a message." if changed and msg else ".")
                   + (" They need more information from you." if new == "waiting" else "")),
                  priority="action" if new == "waiting" else "normal", icon="help",
                  url=f"/my/help/tickets/{t.ref}", action="View request", key=f"ticket:{t.id}:event:{ev.id}")
    db.session.commit()
    flash("Saved. The patient sees this update in their request and notifications.", "success")
    return redirect(url_for("support_staff.view", ref=t.ref))
