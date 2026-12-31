"""Create a demo clinician, patient, wound, scaffold treatments and 6 weekly synthetic scans.

    python -m scripts.seed_demo
Log in with demo@woundscan.local / demo12345
"""
from datetime import datetime, timedelta

from app import bcrypt, create_app, db
from app.models import Patient, ScaffoldTreatment, User, Wound
from app.routes import save_scan
from scripts.synthetic import synthetic_wound

EMAIL, PASSWORD = "demo@woundscan.local", "demo12345"          # clinician demo
PATIENT_EMAIL = "patient@woundscan.local"                        # patient-portal demo
PPC = 60.0


def seed_patient(app):
    """A patient-portal account with 6 weekly photos and scaffold dressing changes."""
    with app.app_context(), app.test_request_context():
        user = User.query.filter_by(email=PATIENT_EMAIL).first()
        if user and user.patients.first():
            print("Demo patient already present.")
            return
        if not user:
            user = User(name="Asha Rao", email=PATIENT_EMAIL, role="patient",
                        password_hash=bcrypt.generate_password_hash(PASSWORD).decode())
            db.session.add(user)
            db.session.commit()
        p = Patient(doctor_id=user.id, mrn=f"P{user.id:06d}", name="Asha Rao", sex="Female",
                    dob=datetime(1966, 8, 3).date(), diabetic=True)
        db.session.add(p)
        db.session.commit()
        w = Wound(patient_id=p.id, label="Right heel wound", location="Right heel",
                  etiology="Diabetic foot ulcer", onset_date=(datetime.now() - timedelta(days=55)).date())
        db.session.add(w)
        db.session.commit()
        start = datetime.now().replace(hour=9, minute=30, second=0, microsecond=0) - timedelta(days=36)
        for i, a in enumerate([11.2, 9.6, 7.7, 6.1, 4.5, 3.2]):
            img, _ = synthetic_wound(a, PPC, seed=20 + i, slough=max(0.03, 0.24 - i * 0.04), necrotic=max(0.0, 0.07 - i * 0.015))
            save_scan(w, img, PPC, taken_at=start + timedelta(days=7 * i), user_id=user.id, calibrated=True,
                      notes=["Started scaffold this week", "Less pain", "Dressing changed by nurse",
                             "Some itching", "Looks smaller", "Feeling good"][i])
        for d, ev in [(0, "application"), (7, "reapplication"), (14, "reapplication"), (21, "reapplication"), (28, "reapplication")]:
            db.session.add(ScaffoldTreatment(wound_id=w.id, applied_on=(start + timedelta(days=d)).date(), event=ev,
                                             product="Collagen–alginate scaffold", collagen_pct=90, alginate_pct=10,
                                             exudate="moderate" if d < 14 else "low", pain_score=max(1, 5 - d // 7),
                                             created_by=user.id))
        db.session.commit()
        print(f"Demo patient created. Log in with {PATIENT_EMAIL} / {PASSWORD}")


def main():
    app = create_app()
    seed_patient(app)
    with app.app_context(), app.test_request_context():
        user = User.query.filter_by(email=EMAIL).first()
        if not user:
            user = User(name="Dr. Demo", email=EMAIL, role="doctor",
                        password_hash=bcrypt.generate_password_hash(PASSWORD).decode())
            db.session.add(user)
            db.session.commit()
        if user.patients.filter_by(mrn="DEMO-001").first():
            print("Demo data already present.")
            return
        p = Patient(doctor_id=user.id, mrn="DEMO-001", name="Demo Patient", sex="Female",
                    dob=datetime(1961, 4, 12).date(), diabetic=True, notes="Synthetic demonstration record.")
        db.session.add(p)
        db.session.commit()
        w = Wound(patient_id=p.id, label="Right heel ulcer", location="Right plantar heel",
                  etiology="Diabetic foot ulcer", onset_date=(datetime.now() - timedelta(days=60)).date())
        db.session.add(w)
        db.session.commit()

        start = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=35)
        areas = [12.0, 10.4, 8.1, 6.3, 4.6, 3.1]
        for i, a in enumerate(areas):
            img, _ = synthetic_wound(a, PPC, seed=i, slough=max(0.03, 0.25 - i * 0.04), necrotic=max(0.0, 0.08 - i * 0.015))
            save_scan(w, img, PPC, taken_at=start + timedelta(days=7 * i), notes=f"Week {i} photo", user_id=user.id)
        for d, ev in [(0, "application"), (7, "reapplication"), (14, "reapplication"), (21, "reapplication"), (28, "reapplication")]:
            db.session.add(ScaffoldTreatment(
                wound_id=w.id, applied_on=(start + timedelta(days=d)).date(), event=ev,
                product="Collagen–alginate scaffold", lot_number=f"CA-24{d:02d}", collagen_pct=90, alginate_pct=10,
                scaffold_size_cm2=16.0 if d < 14 else 9.0, exudate="moderate" if d < 14 else "low",
                pain_score=max(1, 5 - d // 7), created_by=user.id))
        db.session.commit()
        print(f"Demo data created. Log in with {EMAIL} / {PASSWORD}")


if __name__ == "__main__":
    main()
