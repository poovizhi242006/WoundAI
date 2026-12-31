"""Family profiles: one login, several people (the account holder "Me" plus family members).

Each person is their own Patient record under the same account, so wounds, photos, reports, treatments, journal,
reminders and assistant chats never mix between people. The person being viewed is kept in the session and is
always checked against the signed-in account."""
import re
from datetime import date

from flask import Blueprint, abort, flash, redirect, request, session, url_for
from flask_login import current_user, login_required

from . import db
from .models import Patient, Scan, Wound

SESSION_KEY = "active_patient_id"
RELATIONS = ["Mother", "Father", "Wife", "Husband", "Son", "Daughter", "Sister", "Brother", "Grandmother",
             "Grandfather", "Grandson", "Granddaughter", "Aunt", "Uncle", "Other family member"]
SEXES = ["Female", "Male", "Other"]
OTHER_RELATION = "Other family member"
_RELATION_TEXT = re.compile(r"^[^\W\d_][^\W\d_ '\-]*(?:[ '\-][^\W\d_]+)*$")


def clean_relation(choice, typed):
    """The relationship from the list, or the patient's own words when they chose "Other family member".

    Returns (relation, error). Typed text: letters (any script), spaces, ' and -; at most 30 characters."""
    choice = (choice or "").strip()
    if choice not in RELATIONS:
        return None, "Choose how this person is related to you."
    if choice != OTHER_RELATION:
        return choice, None
    typed = " ".join((typed or "").split())
    if not typed:
        return None, "Type how this person is related to you, for example Cousin or Niece."
    if len(typed) > 30 or not _RELATION_TEXT.match(typed):
        return None, "Type the relationship in letters only (up to 30), for example Cousin or Niece."
    if typed.lower() in ("me", "self", "myself"):
        return None, "Choose \"Me\" for your own wound."
    return typed[:1].upper() + typed[1:], None

bp = Blueprint("family", __name__, url_prefix="/my/family")


def people(user=None):
    """Everyone on this account, the account holder first."""
    user = user or current_user
    return user.patients.order_by(Patient.id).all()


def owner(user=None):
    user = user or current_user
    return user.patients.order_by(Patient.id).first()


def _owned(pid, user):
    return user.patients.filter_by(id=pid).first() if pid else None


def _from_request(user):
    """A link to a wound or photo of another family member (e.g. from a notification) shows that person's records."""
    try:
        wid = request.args.get("wound", type=int) or (request.view_args or {}).get("wound_id")
        sid = (request.view_args or {}).get("scan_id")
    except RuntimeError:
        return None
    if wid:
        w = db.session.get(Wound, wid)
        if w and w.patient and w.patient.doctor_id == user.id:
            return w.patient
    if sid:
        s = db.session.get(Scan, sid)
        if s and s.wound and s.wound.patient and s.wound.patient.doctor_id == user.id:
            return s.wound.patient
    return None


def active_patient(user=None):
    """The person whose records are being viewed (always one of this account's own people)."""
    user = user or current_user
    if not getattr(user, "is_authenticated", False) or user.role != "patient":
        return None
    p = _from_request(user)
    if p is not None:
        session[SESSION_KEY] = p.id
        return p
    p = _owned(session.get(SESSION_KEY), user)
    return p or owner(user)


def set_active(p):
    session[SESSION_KEY] = p.id


def _next_mrn(user):
    n = user.patients.count() + 1
    while user.patients.filter_by(mrn=f"P{user.id:06d}-F{n}").first():
        n += 1
    return f"P{user.id:06d}-F{n}"


def read_person(form):
    """Validated new-family-member fields from a form: (values, error)."""
    name = " ".join((form.get("person_name") or "").split())[:120]
    if not name:
        return None, "Enter the family member's name."
    try:
        age = int(form.get("person_age") or "")
    except ValueError:
        return None, "Enter the family member's age in years."
    if not 0 <= age <= 120:
        return None, "Enter an age between 0 and 120."
    relation, err = clean_relation(form.get("person_relation"), form.get("person_relation_other"))
    if err:
        return None, err
    sex = form.get("person_sex") or None
    if sex and sex not in SEXES:
        sex = None
    return dict(name=name, age=age, relation=relation, sex=sex), None


def add_person(user, values):
    p = Patient(doctor_id=user.id, mrn=_next_mrn(user), name=values["name"], sex=values["sex"],
                relation=values["relation"], age_years=values["age"], age_on=date.today())
    db.session.add(p)
    db.session.flush()
    return p


@bp.post("/switch")
@login_required
def switch():
    if current_user.role != "patient":
        abort(403)
    p = _owned(request.form.get("person", type=int), current_user)
    if p is None:
        abort(404)
    set_active(p)
    flash(f"Now showing {p.display_name}'s records.", "info")
    nxt = request.form.get("next") or ""
    if not nxt.startswith("/my/") or "//" in nxt or "\\" in nxt:
        nxt = url_for("portal.home")
    elif re.search(r"/\d+(/|$)", nxt) or "wound=" in nxt:
        # a page of one particular wound, photo or entry belongs to the previous person: go to that section's start
        section = nxt.split("/")[2] if nxt.count("/") >= 2 else ""
        nxt = {"wounds": url_for("portal.wounds"), "scans": url_for("portal.timeline"),
               "journal": url_for("portal.journal")}.get(section, url_for("portal.home"))
    return redirect(nxt)


# Records that point at a person but are not removed with them by a database cascade. Children first.
_KEEP_WITHOUT_PERSON = ("SupportTicket",)  # support conversations stay with the account, just unlinked


def _person_rows(p):
    """Every row elsewhere that belongs to this person, ordered so children go before their parents."""
    order = {"ReminderEvent": 0, "ReminderOccurrence": 1, "CareReminder": 2}
    models = []
    for m in db.Model.registry.mappers:
        cls = m.class_
        if cls is Patient or "patient_id" not in getattr(cls, "__table__", {}).c:
            continue
        models.append(cls)
    models.sort(key=lambda c: order.get(c.__name__, 3))
    return models


@bp.post("/<int:pid>/delete")
@login_required
def delete_person(pid):
    """Delete a family member and all their records (never the account holder)."""
    if current_user.role != "patient":
        abort(403)
    p = _owned(pid, current_user)
    if p is None:
        abort(404)
    if p.id == owner().id:
        flash("Your own profile can't be removed here.", "error")
        return redirect(url_for("portal.home"))
    from flask import current_app
    from sqlalchemy.exc import SQLAlchemyError
    from .routes import _remove_files, photo_files
    name = p.display_name
    files = []
    for w in p.wounds:
        files += [f for s in w.all_scans for f in photo_files(s)]
        files += [r.pdf_path for r in w.reports if r.pdf_path]
        files += [e.audio_path for e in w.journal_entries if e.audio_path]
    try:
        for w in list(p.wounds):
            db.session.delete(w)
        db.session.flush()
        for cls in _person_rows(p):
            for row in cls.query.filter_by(patient_id=p.id).all():
                if cls.__name__ in _KEEP_WITHOUT_PERSON:
                    row.patient_id = None
                else:
                    db.session.delete(row)
            db.session.flush()
        db.session.delete(p)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Family member %s could not be deleted", pid)
        flash(f"We couldn't delete {name}'s records. Nothing was changed. Please try again.", "error")
        return redirect(url_for("portal.home"))
    _remove_files(*files)
    if session.get(SESSION_KEY) == pid:
        session.pop(SESSION_KEY, None)
    flash(f"{name} and all their records were deleted.", "success")
    return redirect(url_for("portal.home"))
