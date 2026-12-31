from datetime import datetime, timedelta

from flask_login import UserMixin

from . import db, login_manager


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(128), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="patient")  # patient / doctor / nurse
    firebase_uid = db.Column(db.String(128), unique=True, index=True)  # set for Google sign-in
    created_at = db.Column(db.DateTime, default=datetime.now)

    patients = db.relationship("Patient", backref="doctor", lazy="dynamic")


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


class Patient(db.Model):
    """A patient record. `doctor_id` is the owning account: the clinician who created it,
    or - in the patient portal - the patient's own login."""

    __tablename__ = "patients"
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    mrn = db.Column(db.String(40), nullable=False)  # medical record number
    name = db.Column(db.String(120), nullable=False)
    dob = db.Column(db.Date)
    sex = db.Column(db.String(10))
    diabetic = db.Column(db.Boolean, default=False)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)
    # Family profiles (patient portal): empty for the account holder; e.g. "Mother" for a family member.
    relation = db.Column(db.String(30))
    age_years = db.Column(db.Integer)    # age given when the family member was added (when no date of birth)
    age_on = db.Column(db.Date)          # the day that age was given, so it stays right over the years

    wounds = db.relationship(
        "Wound", backref="patient", cascade="all, delete-orphan", order_by="Wound.created_at"
    )

    medications = db.relationship("Medication", backref="patient", cascade="all, delete-orphan",
                                  order_by="Medication.created_at")
    history = db.relationship("MedicalHistory", uselist=False, backref="patient", cascade="all, delete-orphan")

    __table_args__ = (db.UniqueConstraint("doctor_id", "mrn", name="uq_patient_mrn"),)

    @property
    def age(self):
        today = datetime.now().date()
        if not self.dob:
            if self.age_years is None:
                return None
            since = self.age_on or today
            return self.age_years + today.year - since.year - ((today.month, today.day) < (since.month, since.day))
        return today.year - self.dob.year - ((today.month, today.day) < (self.dob.month, self.dob.day))

    @property
    def is_family_member(self):
        return bool(self.relation)

    @property
    def display_name(self):
        """'Me' wording is left to the templates; this is the person's own name."""
        return self.name


ETIOLOGIES = [
    "Diabetic foot ulcer",
    "Venous leg ulcer",
    "Pressure injury",
    "Burn",
    "Surgical wound",
    "Traumatic wound",
    "Other",
]


class Wound(db.Model):
    __tablename__ = "wounds"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    label = db.Column(db.String(80), nullable=False)
    location = db.Column(db.String(120))
    etiology = db.Column(db.String(60))
    onset_date = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default="active")  # active / healed
    created_at = db.Column(db.DateTime, default=datetime.now)

    # Every photo row (main photos and their extra views): owns them for deletion.
    all_scans = db.relationship("Scan", back_populates="wound", cascade="all, delete-orphan")
    # One main scan per check-in; extra views of the same visit hang off it (Scan.views).
    scans = db.relationship(
        "Scan",
        primaryjoin="and_(Wound.id == Scan.wound_id, Scan.parent_id.is_(None))",
        order_by="Scan.taken_at",
        viewonly=True,
    )
    # Owns every dressing entry (for deletion). ``treatments`` below is what the app shows and calculates with:
    # entries the patient archived in the Treatment Tracker are left out.
    all_treatments = db.relationship(
        "ScaffoldTreatment",
        backref="wound",
        cascade="all, delete-orphan",
        order_by="ScaffoldTreatment.applied_on",
    )
    treatments = db.relationship(
        "ScaffoldTreatment",
        primaryjoin="and_(Wound.id == ScaffoldTreatment.wound_id, "
                    "func.coalesce(ScaffoldTreatment.archived, False) == False)",
        order_by="ScaffoldTreatment.applied_on",
        viewonly=True,
    )
    reports = db.relationship("MedicalReport", backref="wound", cascade="all, delete-orphan",
                              order_by="MedicalReport.created_at")


TREATMENT_EVENTS = ["application", "reapplication", "removal", "change"]  # "change": general dressing change (not a scaffold cycle)
EXUDATE_LEVELS = ["none", "low", "moderate", "high"]


class ScaffoldTreatment(db.Model):
    """One collagen-alginate scaffold dressing event."""

    __tablename__ = "scaffold_treatments"
    id = db.Column(db.Integer, primary_key=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), nullable=False, index=True)
    applied_on = db.Column(db.Date, nullable=False)
    event = db.Column(db.String(20), nullable=False, default="application")
    product = db.Column(db.String(120))
    lot_number = db.Column(db.String(60))
    collagen_pct = db.Column(db.Integer)  # e.g. 90
    alginate_pct = db.Column(db.Integer)  # e.g. 10
    scaffold_size_cm2 = db.Column(db.Float)
    exudate = db.Column(db.String(20))
    infection_signs = db.Column(db.Boolean, default=False)
    pain_score = db.Column(db.Integer)  # 0-10
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    # Treatment Tracker (dressing history) - all optional, entered by the patient
    dressing_type = db.Column(db.String(120))
    performed_by = db.Column(db.String(120))
    observations = db.Column(db.Text)
    next_due = db.Column(db.Date)                 # next dressing date, only if the patient saved one
    next_status = db.Column(db.String(20))        # "missed" only when the patient confirms the planned change was missed
    archived = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime)

    @property
    def event_label(self):
        return DRESSING_EVENTS.get(self.event, (self.event or "").capitalize())


DRESSING_EVENTS = {"change": "Dressing change", "application": "Scaffold applied", "reapplication": "Scaffold re-applied",
                   "removal": "Dressing removed"}


class Scan(db.Model):
    """A wound photograph plus the AI analysis results."""

    __tablename__ = "scans"
    id = db.Column(db.Integer, primary_key=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), nullable=False, index=True)
    # Set on extra photos taken at the same check-in; None for the main (measured) photo.
    parent_id = db.Column(db.Integer, db.ForeignKey("scans.id"), index=True)
    taken_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    image_path = db.Column(db.String(255), nullable=False)
    mask_path = db.Column(db.String(255))
    overlay_path = db.Column(db.String(255))
    px_per_cm = db.Column(db.Float, nullable=False)
    calibrated = db.Column(db.Boolean, default=False)  # True when a ruler was marked on this photo
    # How the confirmed scale was set (SCALE_SOURCES); None for photos uploaded before this was recorded
    scale_source = db.Column(db.String(20))
    scale_confirmed_at = db.Column(db.DateTime)
    method = db.Column(db.String(30))
    confidence = db.Column(db.Float)
    area_cm2 = db.Column(db.Float)
    perimeter_cm = db.Column(db.Float)
    length_cm = db.Column(db.Float)
    width_cm = db.Column(db.Float)
    granulation_pct = db.Column(db.Float)
    slough_pct = db.Column(db.Float)
    necrotic_pct = db.Column(db.Float)
    epithelial_pct = db.Column(db.Float)
    notes = db.Column(db.Text)
    ai_analysis = db.Column(db.Text)  # JSON assessment from the OpenRouter vision model
    ai_model = db.Column(db.String(80))
    ai_analyzed_at = db.Column(db.DateTime)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    # Patient chose to leave this photo out of healing calculations (graph, area change, comparisons).
    # The photo, its analysis and its history are kept untouched; the flag is reversible.
    excluded_from_tracking = db.Column(db.Boolean, default=False, nullable=False)
    excluded_at = db.Column(db.DateTime)
    excluded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    # The patient confirmed which wound this photo shows, after the app could not match it to the
    # previous photo by itself ('confirmed'). None = not asked or not answered yet.
    wound_check = db.Column(db.String(20))
    wound_check_at = db.Column(db.DateTime)

    wound = db.relationship("Wound", back_populates="all_scans")
    views = db.relationship("Scan", backref=db.backref("parent", remote_side=[id]), order_by="Scan.id",
                            cascade="all, delete-orphan")
    # Patient-reported symptoms and the stored image-quality check for this photo (optional, one row).
    detail = db.relationship("CheckinDetail", uselist=False, backref="scan", cascade="all, delete-orphan")
    # Earlier analyses of this same photo (before a manual correction or re-analysis), oldest first.
    history = db.relationship("ScanAnalysis", backref="scan", cascade="all, delete-orphan",
                              order_by="ScanAnalysis.created_at")
    # Tracking state of this photo (wound detected / possible closure / inconclusive) and its review.
    assessment = db.relationship("ScanAssessment", uselist=False, backref="scan", cascade="all, delete-orphan")

    def derived_path(self, kind):
        """Path of a derived image (isolated / crop) cached next to the original."""
        stem, _ = self.image_path.rsplit(".", 1)
        return f"{stem}_{kind}.jpg"

    @property
    def has_measurement(self):
        """A physical measurement exists on this photo: a validated outline with a confirmed scale.
        Describes the photo itself, whether or not it is used for healing tracking."""
        from .analysis.tracking import review_reason

        return bool(self.calibrated and (self.area_cm2 or 0) > 0 and review_reason(self.method) is None)

    @property
    def measured(self):
        """The photo has a physical measurement AND it counts towards healing tracking.
        Every progress calculation (graph, area change, comparisons, reports) goes through this."""
        return self.has_measurement and not self.excluded_from_tracking

    @property
    def tracked(self):
        return not self.excluded_from_tracking

    @property
    def outlined(self):
        """A validated wound outline exists (with or without a confirmed scale)."""
        from .analysis.tracking import review_reason

        return bool((self.area_cm2 or 0) > 0 and review_reason(self.method) is None)

    @property
    def scale_label(self):
        if not self.calibrated:
            return "No confirmed scale"
        return SCALE_SOURCES.get(self.scale_source or "manual-ruler", "Ruler line marked by hand")

    @property
    def date_issue(self):
        """Why the recorded capture date can't be right, or None. Never guesses a replacement date:
        a photo can't have been taken after it was uploaded, or in the future."""
        now = datetime.now()
        if self.taken_at and self.taken_at > now + timedelta(minutes=5):
            return "The recorded capture date is in the future. Please correct it."
        if self.taken_at and self.created_at and self.taken_at > self.created_at + timedelta(minutes=5):
            return "The recorded capture date is later than the upload time, so it can't be right. Please correct it."
        return None

    @property
    def ai(self):
        import json

        try:
            return json.loads(self.ai_analysis) if self.ai_analysis else None
        except ValueError:
            return None


# --------------------------------------------------------------------------- analysis history & tracking
SCALE_SOURCES = {
    "manual-ruler": "Ruler line marked by hand",
    "detected-ruler": "Detected ruler, confirmed by you",
    "detected-sticker": "Detected calibration sticker, confirmed by you",
}

ANALYSIS_KINDS = {
    "auto": "Automatic analysis",
    "reanalysis": "Re-analysed automatically",
    "manual-box": "Manually corrected (box drawn around the wound)",
    "manual-trace": "Manually corrected (outline traced by a clinician)",
    "patient-trace": "Manually corrected (outline traced by the patient)",
}


class ScanTrackingEvent(db.Model):
    """Audit trail of a patient excluding a photo from healing tracking or restoring it."""

    __tablename__ = "scan_tracking_events"
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(10), nullable=False)  # excluded | restored
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    scan = db.relationship("Scan", backref=db.backref("tracking_events", cascade="all, delete-orphan",
                                                      order_by="ScanTrackingEvent.created_at"))


class ScanAnalysis(db.Model):
    """An earlier analysis of one photo. The Scan row always holds the current result; whenever a
    manual correction or re-analysis replaces it, the previous result is copied here first, with its
    own mask and overlay files, so no analysis is ever overwritten or lost."""

    __tablename__ = "scan_analyses"
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False, default="auto")
    method = db.Column(db.String(30))
    confidence = db.Column(db.Float)
    area_cm2 = db.Column(db.Float)
    perimeter_cm = db.Column(db.Float)
    length_cm = db.Column(db.Float)
    width_cm = db.Column(db.Float)
    granulation_pct = db.Column(db.Float)
    slough_pct = db.Column(db.Float)
    necrotic_pct = db.Column(db.Float)
    epithelial_pct = db.Column(db.Float)
    px_per_cm = db.Column(db.Float)
    calibrated = db.Column(db.Boolean)
    mask_path = db.Column(db.String(255))
    overlay_path = db.Column(db.String(255))
    roi_json = db.Column(db.Text)            # the box used, if any
    analysed_at = db.Column(db.DateTime)     # when this result was produced
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)  # when it was superseded

    @property
    def kind_label(self):
        return ANALYSIS_KINDS.get(self.kind, self.kind)


TRACKING_STATES = {
    "detected": "Wound detected",
    "healing": "Wound appears to be healing",
    "possible-closure": "Possible wound closure detected",
    "inconclusive": "Inconclusive",
}
CLOSURE_STATUSES = {
    "ai-suggested": "AI-suggested, awaiting clinical confirmation",
    "confirmed": "Closure confirmed by a clinician",
    "not-confirmed": "Clinician did not confirm closure",
}


class ScanAssessment(db.Model):
    """Tracking state of one check-in photo and how it was produced.

    ``state`` is an observation from the image analysis, never a diagnosis: 'possible-closure' is only
    set when no open wound could be identified at the previous wound location in a photo of suitable
    quality; a failed detection is 'inconclusive', never 'closed'. Closure is only ever confirmed by a
    clinician (``closure_status`` = 'confirmed'); the AI suggestion and the confirmation stay distinct.
    """

    __tablename__ = "scan_assessments"
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id"), nullable=False, unique=True, index=True)
    state = db.Column(db.String(20), nullable=False)
    reasons_json = db.Column(db.Text)        # specific reasons for an inconclusive result
    notes_json = db.Column(db.Text)          # limitations / comparison notes
    registration_json = db.Column(db.Text)   # alignment with the previous photo, if attempted
    source = db.Column(db.String(20), nullable=False, default="auto")  # see ANALYSIS_KINDS
    corrected_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    corrected_at = db.Column(db.DateTime)
    closure_status = db.Column(db.String(20))  # see CLOSURE_STATUSES; None unless closure was suggested
    closure_reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    closure_reviewer_name = db.Column(db.String(120))
    closure_reviewed_at = db.Column(db.DateTime)
    closure_comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def _json(self, field):
        import json

        try:
            return json.loads(getattr(self, field)) if getattr(self, field) else []
        except ValueError:
            return []

    @property
    def reasons(self):
        return self._json("reasons_json")

    @property
    def notes(self):
        return self._json("notes_json")

    @property
    def registration(self):
        import json

        try:
            return json.loads(self.registration_json) if self.registration_json else None
        except ValueError:
            return None

    @property
    def label(self):
        return TRACKING_STATES.get(self.state, self.state)

    @property
    def source_label(self):
        return ANALYSIS_KINDS.get(self.source, self.source)

    @property
    def manual(self):
        return self.source in ("manual-box", "manual-trace", "patient-trace")

    @property
    def closure_label(self):
        return CLOSURE_STATUSES.get(self.closure_status) if self.closure_status else None


# --------------------------------------------------------------------------- reports & clinical details
SYMPTOMS = [("redness", "Redness"), ("swelling", "Swelling"), ("discharge", "Discharge"), ("odour", "Odour"),
            ("fever", "Fever")]


class CheckinDetail(db.Model):
    """What the patient reported with one photo, and the image-quality check stored at upload time."""

    __tablename__ = "checkin_details"
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id"), nullable=False, unique=True, index=True)
    pain_score = db.Column(db.Integer)          # 0-10, None = not reported
    redness = db.Column(db.Boolean)              # None = not reported
    swelling = db.Column(db.Boolean)
    discharge = db.Column(db.Boolean)
    odour = db.Column(db.Boolean)
    fever = db.Column(db.Boolean)
    other_symptoms = db.Column(db.Text)
    quality_json = db.Column(db.Text)           # analysis.quality.assess() result at upload
    created_at = db.Column(db.DateTime, default=datetime.now)

    @property
    def quality(self):
        import json

        try:
            return json.loads(self.quality_json) if self.quality_json else None
        except ValueError:
            return None

    @property
    def reported(self):
        """Symptoms the patient answered (True or False); unanswered ones are left out."""
        return [(label, getattr(self, key)) for key, label in SYMPTOMS if getattr(self, key) is not None]

    @property
    def has_symptoms(self):
        return self.pain_score is not None or bool(self.reported) or bool(self.other_symptoms)


class MedicalHistory(db.Model):
    """Conditions and allergies the patient (or their clinician) recorded."""

    __tablename__ = "medical_history"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, unique=True, index=True)
    conditions = db.Column(db.Text)
    allergies = db.Column(db.Text)
    other = db.Column(db.Text)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


MED_SOURCES = {"patient": "Patient-reported", "prescribed": "Prescribed (verified)"}
# What kind of medicine it is, as the patient (or clinician) records it. Never inferred from the name.
MED_CATEGORIES = {"antibiotic": "Antibiotic", "pain": "Pain relief", "topical": "Cream, ointment or gel",
                  "antiseptic": "Antiseptic / wound cleanser", "diabetes": "Diabetes medicine",
                  "blood": "Blood pressure / heart / blood thinner", "supplement": "Vitamin or supplement",
                  "other": "Other"}
# Patient-reported adherence: how the patient says they are taking it. Not verified.
MED_ADHERENCE = {"as_prescribed": "Taking it as prescribed", "some_missed": "Missed some doses",
                 "often_missed": "Often missed doses", "stopped": "Stopped taking it"}
# Why a medicine ended: the course finished as planned, or it was stopped early.
MED_STOP_REASONS = {"completed": "Course completed as planned", "discontinued": "Stopped early (discontinued)"}


class Medication(db.Model):
    """A medicine. Patients can only add patient-reported entries; only a clinician account can record a
    verified prescription. The app never suggests or creates medicines itself."""

    __tablename__ = "medications"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    dosage = db.Column(db.String(80))
    frequency = db.Column(db.String(80))
    duration = db.Column(db.String(80))
    start_date = db.Column(db.Date)
    prescriber = db.Column(db.String(120))
    instructions = db.Column(db.Text)
    source = db.Column(db.String(20), nullable=False, default="patient")  # patient / prescribed
    verified_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    # Treatment Tracker - optional
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), index=True)
    route = db.Column(db.String(60))
    end_date = db.Column(db.Date)
    notes = db.Column(db.Text)
    archived = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime)
    category = db.Column(db.String(20))      # MED_CATEGORIES key, or None = not recorded
    adherence = db.Column(db.String(20))     # MED_ADHERENCE key (patient-reported), or None
    stop_reason = db.Column(db.String(20))   # MED_STOP_REASONS key, set when an end date is saved through "Stop"

    wound = db.relationship("Wound", backref="linked_medications")  # wound deleted -> link cleared, medicine kept

    def status(self, today=None):
        """(key, label) from the saved dates only. A record without dates is not assumed to be active."""
        from datetime import date

        today = today or date.today()
        if self.archived:
            return "archived", "Archived"
        if self.stop_reason == "discontinued" and self.end_date and self.end_date <= today:
            return "ended", "Stopped early"
        if self.end_date and self.end_date < today:
            return "ended", "Ended"
        if self.start_date and self.start_date > today:
            return "scheduled", "Starts later"
        if self.start_date and self.end_date:
            return "active", "Active (within saved dates)"
        if self.start_date:
            return "open", "Started · no end date saved"
        return "unknown", "Dates not recorded"

    @property
    def verified(self):
        return self.source == "prescribed" and self.verified_by is not None

    @property
    def is_past(self):
        """Finished: the end date has passed, or it was stopped early on or before today."""
        from datetime import date

        return self.status(date.today())[0] == "ended"

    @property
    def category_label(self):
        return MED_CATEGORIES.get(self.category) if self.category else None

    @property
    def adherence_label(self):
        return MED_ADHERENCE.get(self.adherence) if self.adherence else None

    def course_status(self, today=None):
        """(key, label) for reports: Active / Completed / Discontinued / Not started yet / Not recorded.
        From the saved dates and the saved reason only; a record without dates is never assumed to be active."""
        from datetime import date

        today = today or date.today()
        if self.stop_reason == "discontinued" and self.end_date and self.end_date <= today:
            return "discontinued", "Discontinued"
        if self.end_date and self.end_date < today:
            return "completed", "Completed"
        if self.start_date and self.start_date > today:
            return "scheduled", "Not started yet"
        if self.start_date:
            return "active", "Active"
        return "unknown", "Status not recorded"


class DemoPrescription(db.Model):
    """A synthetic sample prescription the patient chose to add, to see how a prescription appears in the app,
    the chatbot and reports. Kept apart from Medication so it can never be mistaken for, or mixed with, a real
    record. Its items are fictional (see app/demo_rx.py) and stored as they were when it was added."""

    __tablename__ = "demo_prescriptions"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), index=True)   # None = not linked to one wound
    items = db.Column(db.Text, nullable=False)          # JSON list, copied from demo_rx.DEMO_ITEMS
    created_at = db.Column(db.DateTime, default=datetime.now)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    patient = db.relationship("Patient", backref=db.backref("demo_prescriptions", cascade="all, delete-orphan",
                                                            lazy="dynamic"))
    wound = db.relationship("Wound")

    @property
    def item_list(self):
        import json

        try:
            return json.loads(self.items or "[]")
        except ValueError:
            return []


class MedicalReport(db.Model):
    """A generated wound report. The content is frozen in ``snapshot`` (JSON) and the PDF kept on disk,
    so a later report never changes an earlier one."""

    __tablename__ = "medical_reports"
    id = db.Column(db.Integer, primary_key=True)
    report_no = db.Column(db.String(32), nullable=False, unique=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    snapshot = db.Column(db.Text, nullable=False)
    pdf_path = db.Column(db.String(255))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    # Clinician review (empty until a clinician account reviews it)
    review_status = db.Column(db.String(20), nullable=False, default="unreviewed")  # unreviewed / reviewed
    reviewer_name = db.Column(db.String(120))
    review_comments = db.Column(db.Text)
    reviewed_at = db.Column(db.DateTime)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    patient = db.relationship("Patient", backref=db.backref("reports", cascade="all, delete-orphan",
                                                            order_by="MedicalReport.created_at"))

    @property
    def data(self):
        import json

        return json.loads(self.snapshot)


# --------------------------------------------------------------------------- patient chat assistant
CHAT_LANGUAGES = {"en": "English", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "hi": "Hindi"}


class ChatConversation(db.Model):
    """One assistant conversation. Owned by the signed-in user; never shown to anyone else."""

    __tablename__ = "chat_conversations"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), index=True)
    title = db.Column(db.String(120), nullable=False, default="New chat")
    title_auto = db.Column(db.Boolean, nullable=False, default=True)   # False once the patient renames it
    language = db.Column(db.String(5))                                   # language of the latest reply
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, index=True)

    messages = db.relationship("ChatMessage", backref="conversation", cascade="all, delete-orphan",
                               order_by="ChatMessage.id", lazy="dynamic")


class ChatMessage(db.Model):
    """A saved chat turn. Text only: voice input is turned into text in the browser and no audio is stored."""

    __tablename__ = "chat_messages"
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("chat_conversations.id"), nullable=False, index=True)
    role = db.Column(db.String(12), nullable=False)          # user / assistant
    content = db.Column(db.Text, nullable=False)
    language = db.Column(db.String(5))
    status = db.Column(db.String(12), nullable=False, default="ok")  # user: pending / answered / failed
    error = db.Column(db.String(300))
    model = db.Column(db.String(80))
    client_id = db.Column(db.String(64), index=True)         # stops a double click sending the question twice
    created_at = db.Column(db.DateTime, default=datetime.now)


class ChatPreference(db.Model):
    __tablename__ = "chat_preferences"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True, index=True)
    language = db.Column(db.String(5), nullable=False, default="auto")  # auto / en / ta / te / kn
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


# --------------------------------------------------------------------------- treatment tracker
TREATMENT_CATEGORIES = {
    "cleaning": "Wound cleaning",
    "dressing": "Dressing care",
    "topical": "Topical treatment",
    "surgical": "Surgical wound care",
    "other": "Other clinician-directed care",
}
MED_ROUTES = ["Oral", "Topical", "Injection", "Intravenous", "Other"]


class Treatment(db.Model):
    """A treatment the patient records as recommended or provided by their care team. WoundScan AI never
    chooses or suggests treatments; every field is entered by the patient (or a clinician)."""

    __tablename__ = "treatments"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(20), nullable=False, default="other")
    description = db.Column(db.Text)
    start_date = db.Column(db.Date, nullable=False)
    expected_end = db.Column(db.Date)
    completed_on = db.Column(db.Date)
    clinician = db.Column(db.String(120))
    review_date = db.Column(db.Date)
    notes = db.Column(db.Text)
    frequency = db.Column(db.String(80))     # e.g. "every 2 days", as the care team said
    instructions = db.Column(db.Text)        # wound-care instructions from the care team, as entered
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now)

    wound = db.relationship("Wound", backref=db.backref("care_treatments", cascade="all, delete-orphan"))

    @property
    def category_label(self):
        return TREATMENT_CATEGORIES.get(self.category, "Other clinician-directed care")

    def status(self, today=None):
        from datetime import date

        today = today or date.today()
        if self.archived:
            return "archived", "Archived"
        if self.completed_on:
            return "completed", "Completed"
        if self.start_date > today:
            return "scheduled", "Scheduled"
        return "active", "Active"

    def end_for_period(self, today=None):
        """Last day of the treatment period: completion date, else today (an expected end is a plan, not a fact)."""
        from datetime import date

        today = today or date.today()
        if self.completed_on:
            return self.completed_on
        return min(today, self.expected_end) if self.expected_end and self.expected_end < today else today


class CareActivity(db.Model):
    """Audit trail for the Treatment Tracker timeline (created / updated / completed / archived)."""

    __tablename__ = "care_activities"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), index=True)
    kind = db.Column(db.String(20), nullable=False)      # treatment / medication / dressing / reminder
    ref_id = db.Column(db.Integer)
    action = db.Column(db.String(20), nullable=False)    # created / updated / completed / archived / restored
    summary = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)

    wound = db.relationship("Wound", backref=db.backref("care_activities", cascade="all, delete-orphan"))


REMINDER_KINDS = {"medication": "Medication", "dressing": "Dressing change", "cleaning": "Wound cleaning",
                  "appointment": "Doctor appointment", "followup": "Follow-up visit", "photo": "Wound photo check-in",
                  "journal": "Daily Wound Journal", "review": "Treatment review", "general": "General care",
                  "custom": "Custom", "other": "Other"}
# Which Settings > Notifications switch governs each kind (Settings has one switch per group).
REMINDER_PREF_GROUP = {"medication": "medication", "dressing": "dressing", "cleaning": "dressing", "appointment": "appointment",
                       "followup": "appointment", "review": "review"}
REMINDER_REPEATS = {"none": "Does not repeat", "daily": "Every day", "interval": "Every few days", "weekly": "Weekly on chosen days",
                    "monthly": "Monthly on the same date"}
REMINDER_STATUSES = {"active": "Active", "paused": "Paused", "cancelled": "Cancelled"}
# Who the schedule came from. Both are entered by the patient; nothing here is clinician-verified.
REMINDER_SOURCES = {"self": "My own reminder", "care_team": "From my care team's instructions"}


class CareReminder(db.Model):
    """A Care Reminder the patient created. Shown in the app (and, if the patient allows it, as a browser notification
    while WoundScan AI is open); no e-mail, SMS or push message is sent.

    One-off reminders keep their state on this row: due_on/due_time are the current schedule (original_due_* keep the
    first one after a reschedule), done_at and snoozed_until as before. A repeating reminder (repeat != "none") is a
    series that starts on due_on; the state of each of its occurrences lives in ReminderOccurrence."""

    __tablename__ = "care_reminders"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), index=True)
    kind = db.Column(db.String(20), nullable=False, default="other")
    title = db.Column(db.String(160), nullable=False)
    due_on = db.Column(db.Date, nullable=False)
    due_time = db.Column(db.String(5))                   # "HH:MM", optional
    notes = db.Column(db.Text)
    source_kind = db.Column(db.String(20))               # treatment / medication / dressing
    source_id = db.Column(db.Integer)
    done_at = db.Column(db.DateTime)
    snoozed_until = db.Column(db.DateTime)              # alert hidden until then; the due date is unchanged
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now)
    # Care Reminders panel (added columns; older rows read as one-off, active reminders)
    description = db.Column(db.Text)
    repeat = db.Column(db.String(10), default="none")    # see REMINDER_REPEATS
    repeat_every = db.Column(db.Integer, default=1)      # "interval": every N days
    repeat_days = db.Column(db.String(20))               # "weekly": weekdays "0,2,4" (Monday = 0)
    end_on = db.Column(db.Date)                          # last date of a repeating reminder (optional)
    status = db.Column(db.String(12), default="active")  # see REMINDER_STATUSES
    paused_on = db.Column(db.Date)                       # while paused: first date without occurrences
    cancelled_at = db.Column(db.DateTime)
    original_due_on = db.Column(db.Date)                 # one-off: the schedule before the first reschedule
    original_due_time = db.Column(db.String(5))
    tz = db.Column(db.String(64))                        # patient's timezone when the reminder was saved
    notify = db.Column(db.Boolean, default=True)         # show alerts for this reminder
    source = db.Column(db.String(12), default="self")    # see REMINDER_SOURCES
    parent_id = db.Column(db.Integer)                    # series continued from (schedule change keeps history)

    wound = db.relationship("Wound", backref=db.backref("care_reminders", cascade="all, delete-orphan"))
    occurrences = db.relationship("ReminderOccurrence", backref="reminder", cascade="all, delete-orphan")
    events = db.relationship("ReminderEvent", backref="reminder", cascade="all, delete-orphan",
                             order_by="ReminderEvent.created_at")

    @property
    def kind_label(self):
        return REMINDER_KINDS.get(self.kind, "Other")

    @property
    def repeats(self):
        return (self.repeat or "none") != "none"

    @property
    def lifecycle(self):
        return self.status or "active"

    @property
    def weekdays(self):
        return [int(x) for x in (self.repeat_days or "").split(",") if x.strip().isdigit() and int(x) < 7]

    @property
    def repeat_label(self):
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        rep = self.repeat or "none"
        if rep == "interval":
            n = self.repeat_every or 1
            return "Every day" if n == 1 else f"Every {n} days"
        if rep == "weekly":
            days = self.weekdays or [self.due_on.weekday()]
            return "Every day" if len(days) == 7 else "Weekly · " + ", ".join(names[d] for d in sorted(days))
        if rep == "monthly":
            return f"Monthly on day {self.due_on.day}"
        return REMINDER_REPEATS.get(rep, "Does not repeat")

    def state(self, today=None):
        from datetime import date

        today = today or date.today()
        if self.done_at:
            return "done", "Done"
        if self.due_on < today:
            return "overdue", "Overdue"
        if self.due_on == today:
            return "today", "Due today"
        return "upcoming", "Upcoming"


class ReminderOccurrence(db.Model):
    """What the patient did with one occurrence of a repeating reminder. Only stored once they act on it; an occurrence
    without a row is simply scheduled (and, once its time passes, awaiting confirmation - never assumed missed)."""

    __tablename__ = "reminder_occurrences"
    id = db.Column(db.Integer, primary_key=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey("care_reminders.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    occ_date = db.Column(db.Date, nullable=False)        # the date the series scheduled it for (never changed)
    occ_time = db.Column(db.String(5))                   # the time the series scheduled it for
    moved_on = db.Column(db.Date)                        # rescheduled to (this occurrence only)
    moved_time = db.Column(db.String(5))
    snoozed_until = db.Column(db.DateTime)
    done_at = db.Column(db.DateTime)
    skipped_at = db.Column(db.DateTime)                  # patient cancelled this one occurrence
    updated_at = db.Column(db.DateTime, default=datetime.now)

    __table_args__ = (db.UniqueConstraint("reminder_id", "occ_date", name="uq_reminder_occurrence"),)


REMINDER_ACTIONS = {"created": "Created", "edited": "Edited", "completed": "Marked done", "uncompleted": "Marked not done",
                    "snoozed": "Snoozed", "unsnoozed": "Snooze removed", "rescheduled": "Rescheduled",
                    "skipped": "Cancelled this time", "unskipped": "Restored", "paused": "Paused", "resumed": "Resumed",
                    "cancelled": "Cancelled", "restored": "Restored", "continued": "Schedule changed"}


class ReminderEvent(db.Model):
    """History of a Care Reminder: every change the patient made, with the schedule before and after."""

    __tablename__ = "reminder_events"
    id = db.Column(db.Integer, primary_key=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey("care_reminders.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    occ_date = db.Column(db.Date)                        # the occurrence it concerns (repeating reminders)
    action = db.Column(db.String(16), nullable=False)    # see REMINDER_ACTIONS
    from_at = db.Column(db.String(20))                   # "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM"
    to_at = db.Column(db.String(20))
    detail = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)

    @property
    def label(self):
        return REMINDER_ACTIONS.get(self.action, self.action.title())


# --------------------------------------------------------------------------- daily wound journal
# Everything here is patient-reported. None of it is an AI finding or a clinical assessment.
JOURNAL_STATES = {"absent": "Not noticed", "present": "Present", "improved": "Less than before",
                  "increased": "More than before", "unsure": "Unsure"}
JOURNAL_CHANGES = [("redness", "Redness"), ("swelling", "Swelling"), ("colour", "Change in wound colour"),
                   ("appearance", "Change in wound appearance"), ("discharge", "Discharge"), ("odour", "Unusual odour"),
                   ("bleeding", "Bleeding"), ("skin", "Change in surrounding skin")]
JOURNAL_FEELINGS = [("itching", "Itching"), ("tenderness", "Tenderness")]
JOURNAL_DISCOMFORT = {"none": "None", "mild": "Mild", "moderate": "Moderate", "severe": "Severe"}
JOURNAL_LANGS = {"en": "English", "ta": "தமிழ் (Tamil)", "te": "తెలుగు (Telugu)", "kn": "ಕನ್ನಡ (Kannada)"}
JOURNAL_REFLECTIONS = [("felt_today", "How did you feel today?"), ("changes_since", "What changed since your last check-in?"),
                       ("concerns", "Is anything worrying you?"), ("doctor_questions", "What do you want to ask or tell your doctor?"),
                       ("notes", "Personal notes about your journey")]


class JournalEntry(db.Model):
    """One daily check-in in the patient's Daily Wound Journal (patient-reported)."""

    __tablename__ = "journal_entries"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    wound_id = db.Column(db.Integer, db.ForeignKey("wounds.id"), nullable=False, index=True)
    entry_date = db.Column(db.Date, nullable=False, index=True)
    entry_time = db.Column(db.String(5))                 # "HH:MM", optional
    status = db.Column(db.String(12), nullable=False, default="submitted")  # draft / submitted
    title = db.Column(db.String(160))
    observation = db.Column(db.Text)
    pain = db.Column(db.Integer)                          # 0-10; None = not recorded (never assumed 0)
    pain_desc = db.Column(db.String(300))
    discomfort = db.Column(db.String(12))                 # JOURNAL_DISCOMFORT key or None
    # JOURNAL_STATES key per item, None = not answered
    itching = db.Column(db.String(12))
    tenderness = db.Column(db.String(12))
    redness = db.Column(db.String(12))
    swelling = db.Column(db.String(12))
    colour = db.Column(db.String(12))
    appearance = db.Column(db.String(12))
    discharge = db.Column(db.String(12))
    odour = db.Column(db.String(12))
    bleeding = db.Column(db.String(12))
    skin = db.Column(db.String(12))
    felt_today = db.Column(db.Text)
    changes_since = db.Column(db.Text)
    concerns = db.Column(db.Text)
    doctor_questions = db.Column(db.Text)
    notes = db.Column(db.Text)
    voice_used = db.Column(db.Boolean, nullable=False, default=False)   # some text was dictated (speech to text)
    voice_lang = db.Column(db.String(5))
    audio_path = db.Column(db.String(255))               # only saved after the patient ticked the consent box
    audio_mime = db.Column(db.String(40))
    audio_seconds = db.Column(db.Integer)
    audio_consent_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now)

    wound = db.relationship("Wound", backref=db.backref("journal_entries", cascade="all, delete-orphan"))
    photos = db.relationship("JournalPhoto", backref="entry", cascade="all, delete-orphan", order_by="JournalPhoto.id")

    @property
    def is_draft(self):
        return self.status == "draft"

    @property
    def when(self):
        from datetime import time

        try:
            h, m = (int(x) for x in (self.entry_time or "").split(":"))
            t = time(h, m)
        except ValueError:
            t = time(0, 0)
        return datetime.combine(self.entry_date, t)

    def answered(self, keys=None):
        """[(key, label, state_key, state_label)] for the answered symptom items."""
        out = []
        for k, label in (keys or JOURNAL_CHANGES + JOURNAL_FEELINGS):
            v = getattr(self, k)
            if v in JOURNAL_STATES:
                out.append((k, label, v, JOURNAL_STATES[v]))
        return out

    @property
    def reported(self):
        """Items the patient said were present or more than before."""
        return [a for a in self.answered() if a[2] in ("present", "increased")]

    @property
    def has_reflection(self):
        return any(getattr(self, k) for k, _ in JOURNAL_REFLECTIONS)

    @property
    def concerning(self):
        """Patient-reported items that deserve a neutral 'contact your care team' note. Not a clinical judgement."""
        items = [label.lower() for k, label, s, _ in self.answered(JOURNAL_CHANGES)
                 if s in ("present", "increased") and k in ("redness", "swelling", "discharge", "odour", "bleeding")]
        if self.pain is not None and self.pain >= 7:
            items.insert(0, f"pain {self.pain}/10")
        if self.discomfort == "severe":
            items.append("severe discomfort")
        return items


class JournalPhoto(db.Model):
    """Link between a journal entry and an existing wound photo (no copy of the photo is made)."""

    __tablename__ = "journal_photos"
    __table_args__ = (db.UniqueConstraint("entry_id", "scan_id"),)
    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=False, index=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id"), nullable=False, index=True)
    note = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=datetime.now)

    scan = db.relationship("Scan", backref=db.backref("journal_links", cascade="all, delete-orphan"))


# --------------------------------------------------------------------------- settings / preferences
# Display and comfort preferences of one signed-in account. Never holds medical data.
PREF_THEMES = {"light": "Light", "dark": "Dark", "system": "System default"}
PREF_TEXT = {"md": "Standard", "lg": "Large", "xl": "Larger", "xxl": "Largest"}
PREF_DENSITY = {"standard": "Standard", "comfortable": "Comfortable", "compact": "Compact"}
# Interface languages whose translations exist. Others are listed in Settings as not yet available.
UI_LANGUAGES = {"en": "English"}
REMINDER_PREF_KINDS = ("dressing", "medication", "appointment", "review", "other")


class UserPreference(db.Model):
    __tablename__ = "user_preferences"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True, index=True)
    theme = db.Column(db.String(10), nullable=False, default="light")
    text_size = db.Column(db.String(4), nullable=False, default="md")
    density = db.Column(db.String(12), nullable=False, default="standard")
    comfort = db.Column(db.Boolean, nullable=False, default=False)
    high_contrast = db.Column(db.Boolean, nullable=False, default=False)
    reduce_motion = db.Column(db.Boolean, nullable=False, default=False)
    strong_focus = db.Column(db.Boolean, nullable=False, default=False)
    ui_lang = db.Column(db.String(5), nullable=False, default="en")
    voice_lang = db.Column(db.String(5), nullable=False, default="en")
    reminder_time = db.Column(db.String(5))            # "HH:MM": default time for new reminders and untimed alerts
    quiet_start = db.Column(db.String(5))              # no in-app reminder alerts between these times
    quiet_end = db.Column(db.String(5))
    in_app_alerts = db.Column(db.Boolean, nullable=False, default=True)
    remind_dressing = db.Column(db.Boolean, nullable=False, default=True)
    remind_medication = db.Column(db.Boolean, nullable=False, default=True)
    remind_appointment = db.Column(db.Boolean, nullable=False, default=True)
    remind_review = db.Column(db.Boolean, nullable=False, default=True)
    remind_other = db.Column(db.Boolean, nullable=False, default=True)
    alerts_snoozed_until = db.Column(db.DateTime)
    share_ai_records = db.Column(db.Boolean, nullable=False, default=True)      # assistant may read my records
    share_journal_reports = db.Column(db.Boolean, nullable=False, default=True) # journal section in my medical reports
    demo_mode = db.Column(db.Boolean, nullable=False, default=False)  # show the synthetic demo prescription
    deletion_requested_at = db.Column(db.DateTime)
    timezone = db.Column(db.String(64))                # IANA name from the patient's device, e.g. "Asia/Kolkata"
    browser_alerts = db.Column(db.Boolean, default=False)  # browser notifications while WoundScan AI is open
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def reminds(self, kind):
        k = REMINDER_PREF_GROUP.get(kind, "other")
        return bool(getattr(self, f"remind_{k}"))


# --------------------------------------------------------------------------- notification centre
NOTIFICATION_CATEGORIES = {"care": "Care Reminders", "wound": "Wound Updates", "treatment": "Treatment",
                           "journal": "Journal", "report": "Medical Reports", "account": "Account & Security"}
NOTIFICATION_CATEGORY_ICONS = {"care": "alarm", "wound": "camera", "treatment": "pill", "journal": "book",
                               "report": "report", "account": "shield"}
# Ordinary updates are "normal". Nothing in WoundScan AI is labelled an emergency.
NOTIFICATION_PRIORITIES = {"normal": "Normal", "important": "Important", "action": "Action required"}


class Notification(db.Model):
    """One entry in a patient's notification centre. It is only ever written in the same request as the event it
    describes (a saved record, a finished analysis, a sign-in, a due Care Reminder), so it never announces something
    that did not happen. Rows belong to one account (user_id) and are only read or changed for that account.

    dedupe_key makes processing the same event twice harmless: one row per (user_id, dedupe_key). A deleted
    notification is kept as a hidden row (deleted_at) so the same event cannot bring it back."""

    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), index=True)
    category = db.Column(db.String(12), nullable=False)          # see NOTIFICATION_CATEGORIES
    event = db.Column(db.String(32), nullable=False)             # e.g. scan_uploaded, reminder_due, sign_in
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.String(500))
    priority = db.Column(db.String(10), nullable=False, default="normal")  # see NOTIFICATION_PRIORITIES
    icon = db.Column(db.String(24))
    wound_id = db.Column(db.Integer)                             # no foreign key: the note outlives a deleted wound
    wound_label = db.Column(db.String(160))
    entity_type = db.Column(db.String(20))                       # scan / report / journal / reminder / treatment / ...
    entity_id = db.Column(db.Integer)
    entity_key = db.Column(db.String(40))                        # e.g. a reminder occurrence "12:2026-12-09"
    action_url = db.Column(db.String(300))                       # always an in-app path ("/my/...")
    action_label = db.Column(db.String(40))
    dedupe_key = db.Column(db.String(160))
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)
    read_at = db.Column(db.DateTime)
    deleted_at = db.Column(db.DateTime)

    __table_args__ = (db.UniqueConstraint("user_id", "dedupe_key", name="uq_notification_dedupe"),)

    @property
    def is_read(self):
        return self.read_at is not None

    @property
    def category_label(self):
        return NOTIFICATION_CATEGORIES.get(self.category, "Update")

    @property
    def priority_label(self):
        return NOTIFICATION_PRIORITIES.get(self.priority, "Normal")


# --------------------------------------------------------------------------- help & support
SUPPORT_CATEGORIES = {"account": "Account problem", "upload": "Photo upload problem", "ai": "AI analysis problem",
                      "measurement": "Measurement problem", "progress": "Healing Progress problem",
                      "treatment": "Treatment Tracker problem", "reminder": "Care Reminder problem",
                      "report": "Medical Report problem", "other": "Other"}
SUPPORT_STATUSES = {"submitted": "Submitted", "review": "Under Review", "waiting": "Waiting for Information",
                    "resolved": "Resolved", "closed": "Closed"}


class SupportTicket(db.Model):
    """A support request a patient submitted from Help & Support. Visible only to that account and to the support
    staff accounts named in SUPPORT_STAFF_EMAILS. Its status changes only when a staff member changes it."""

    __tablename__ = "support_tickets"
    id = db.Column(db.Integer, primary_key=True)
    ref = db.Column(db.String(16), nullable=False, unique=True, index=True)   # public ticket id, e.g. WS-7K3P9Q
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), index=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190))
    category = db.Column(db.String(20), nullable=False)
    subject = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(12), nullable=False, default="submitted")
    attachment_path = db.Column(db.String(200))            # relative to UPLOAD_FOLDER/support
    attachment_name = db.Column(db.String(160))
    attachment_mime = db.Column(db.String(60))
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.now)

    user = db.relationship("User")
    events = db.relationship("SupportTicketEvent", backref="ticket", cascade="all, delete-orphan",
                             order_by="SupportTicketEvent.created_at")

    @property
    def category_label(self):
        return SUPPORT_CATEGORIES.get(self.category, "Other")

    @property
    def status_label(self):
        return SUPPORT_STATUSES.get(self.status, self.status.title())

    @property
    def is_open(self):
        return self.status not in ("resolved", "closed")


class SupportTicketEvent(db.Model):
    """History of a support request: submission, information the patient added, and status changes or messages
    written by support staff. Nothing is generated automatically."""

    __tablename__ = "support_ticket_events"
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("support_tickets.id"), nullable=False, index=True)
    kind = db.Column(db.String(12), nullable=False)        # submitted / patient_note / status / staff_note
    author = db.Column(db.String(10), nullable=False)      # patient / staff
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    status_from = db.Column(db.String(12))
    status_to = db.Column(db.String(12))
    body = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)
