"""Demo prescription: a synthetic, clearly labelled sample that shows how a prescription appears in the Treatment
Tracker, the chatbot and medical reports.

Rules:
- The items are fictional ("Demo Item A/B"), with no real medicine names and no doses. Nothing here is advice.
- It is stored in its own table (DemoPrescription), never in Medication, so it is never counted, listed or
  summarised as one of the patient's medicines, and real prescription status is always worked out without it.
- Every place that shows it carries DEMO_LABEL.
"""
import json

from . import db
from .models import DemoPrescription

DEMO_LABEL = "DEMO PRESCRIPTION – NOT A REAL PRESCRIPTION"
DEMO_PURPOSE = ("Synthetic sample data that shows how a prescription would appear in WoundScan AI. It was not written "
                "by a doctor, nurse or pharmacist, it is not medical advice, and it must not be used for treatment.")
DEMO_NOTE = ("The items are fictional and have no dose. Real medicines are only those recorded in your medication "
             "records; a prescription is only real when your clinician has recorded and verified it.")
DEMO_ITEMS = [
    {"item": "Demo Item A (fictional wound gel)", "type": "Topical – example only", "dose": "None – fictional item",
     "how_often": "Example text: once a day", "duration": "Example text: 7 days",
     "instructions": "Example text only: follow your own clinician's instructions"},
    {"item": "Demo Item B (fictional dressing pad)", "type": "Dressing – example only", "dose": "None – fictional item",
     "how_often": "Example text: every 2 days", "duration": "Example text: 14 days",
     "instructions": "Example text only: follow your own nurse's instructions"},
]


# Medical report section "Demo Prescription – For Demonstration Only" (every newly generated report).
# General, sample wound-care information only: no medicine names, no doses, nothing chosen for this patient.
REPORT_TITLE = "Demo Prescription – For Demonstration Only"
REPORT_DISCLAIMER = "DEMO ONLY – NOT A REAL PRESCRIPTION – NOT FOR MEDICAL USE."
REPORT_PURPOSE = ("This section shows how written wound-care instructions could appear in a report. It is sample text, "
                  "not written for this patient by a doctor, nurse or pharmacist. It contains no medicines or doses and "
                  "does not change or replace any instruction from the patient's care team.")
REPORT_GUIDANCE = [
    ("Sample wound-care recommendations", [
        "Follow the wound-care plan given by the treating doctor or nurse.",
        "Keep the wound covered with the dressing type the care team chose.",
        "Record a wound photo and a journal entry at the intervals the care team suggests."]),
    ("General cleaning", [
        "Wash hands with soap and water before and after touching the wound or dressing.",
        "Clean the wound only in the way the care team demonstrated.",
        "Pat the surrounding skin dry gently; do not rub the wound."]),
    ("Dressing care", [
        "Change the dressing only as often as instructed, or sooner if it becomes wet, dirty or loose.",
        "Keep spare dressings clean, dry and sealed until use.",
        "Note the date of each dressing change in the Treatment Tracker."]),
    ("Precautions", [
        "Do not apply creams, powders or home remedies unless the care team advised them.",
        "Avoid pressure, rubbing or tight footwear or clothing over the wound.",
        "Seek medical advice promptly for spreading redness, warmth, swelling, pus, a bad smell, fever or increasing pain."]),
    ("Follow-up suggestions", [
        "Keep all review appointments with the care team.",
        "Bring this report and recent wound photos to the next appointment.",
        "Ask the care team which changes they want to be told about between visits."]),
]


# Prescription-style layout (format 2, reports generated from this version on). Fictional entries only: no real
# medicine names; the strength, dosage, frequency and duration are made-up example values, each marked "(sample)".
RX_HEADING = "DEMO PRESCRIPTION"
RX_ROWS = [
    {"name": "Sample Medication A", "strength": "250 mg (sample)", "dosage": "1 tablet (sample)",
     "frequency": "Twice daily (sample)", "duration": "5 days (sample)"},
    {"name": "Sample Medication B", "strength": "100 mg (sample)", "dosage": "1 capsule (sample)",
     "frequency": "Once daily (sample)", "duration": "7 days (sample)"},
    {"name": "Sample Topical Product C", "strength": "1% (sample)", "dosage": "Thin layer (sample)",
     "frequency": "Once daily after cleaning (sample)", "duration": "10 days (sample)"},
]
RX_ITEMS = [r["name"] for r in RX_ROWS]
RX_INSTRUCTIONS = [
    "Follow the wound-care instructions provided by your healthcare professional.",
    "Maintain appropriate wound hygiene.",
    "Follow the dressing-care routine recommended by your care team.",
    "Attend scheduled follow-up appointments.",
]
RX_DISCLAIMER = "NOT A REAL PRESCRIPTION – NOT FOR MEDICAL USE."
RX_NOTE = ("The medication entries are illustrative placeholders and do not represent prescribed medicines or "
           "treatment instructions. All strengths, dosages, frequencies and durations are fictional sample values.")


# Prescription layout (format 3, reports generated from this version on): reads like a normal prescription with common
# wound-related medicines and example doses chosen for the demonstration (not for this patient). One short line at
# the end still says it is a demo, so a patient never mistakes it for their doctor's prescription.
RX3_TITLE = "Prescription"
RX3_HEADING = "PRESCRIPTION"
def _row(name, strength, dosage, frequency, duration):
    return {"name": name, "strength": strength, "dosage": dosage, "frequency": frequency, "duration": duration}


# Six demonstration lists of common wound-related medicines. No name appears in more than one list, so a patient's
# wounds show different medicines. Example doses chosen for the demonstration, not for any patient.
RX3_SETS = [
    [_row("Paracetamol", "500 mg", "1 tablet", "Every 8 hours, only if needed for pain", "5 days"),
     _row("Vitamin C (Ascorbic acid)", "500 mg", "1 tablet", "Once daily after food", "14 days"),
     _row("Zinc sulphate", "20 mg", "1 tablet", "Once daily after food", "14 days"),
     _row("Povidone-iodine solution", "5%", "Clean the wound gently", "At each dressing change", "7 days")],
    [_row("Ibuprofen", "400 mg", "1 tablet", "Every 8 hours after food, only if needed for pain", "3 days"),
     _row("Vitamin B-complex", "—", "1 capsule", "Once daily after food", "21 days"),
     _row("Chlorhexidine solution", "0.05%", "Clean the wound gently", "At each dressing change", "7 days"),
     _row("Silver sulfadiazine cream", "1%", "Thin layer on the wound", "Once daily after cleaning", "10 days")],
    [_row("Diclofenac sodium", "50 mg", "1 tablet", "Twice daily after food, only if needed for pain", "3 days"),
     _row("Vitamin E", "400 IU", "1 capsule", "Once daily after food", "14 days"),
     _row("Normal saline", "0.9%", "Rinse the wound", "At each dressing change", "10 days"),
     _row("Hydrogel wound gel", "—", "Thin layer on the wound", "At each dressing change", "10 days")],
    [_row("Aceclofenac", "100 mg", "1 tablet", "Twice daily after food, only if needed for pain", "3 days"),
     _row("Bromelain with trypsin", "90 mg / 48 mg", "1 tablet", "Three times daily before food", "5 days"),
     _row("Mupirocin ointment", "2%", "Thin layer on the wound", "Twice daily", "7 days"),
     _row("Cetirizine", "10 mg", "1 tablet", "Once at night, only if itching", "5 days")],
    [_row("Calcium with Vitamin D3", "500 mg / 250 IU", "1 tablet", "Once daily after food", "30 days"),
     _row("Ferrous sulphate", "200 mg", "1 tablet", "Once daily after food", "30 days"),
     _row("Fusidic acid cream", "2%", "Thin layer on the wound", "Three times daily", "7 days"),
     _row("Collagen wound powder", "—", "Sprinkle a thin layer", "At each dressing change", "14 days")],
    [_row("Naproxen", "250 mg", "1 tablet", "Twice daily after food, only if needed for pain", "3 days"),
     _row("Methylcobalamin (Vitamin B12)", "1500 mcg", "1 tablet", "Once daily", "30 days"),
     _row("Medical-grade honey gel", "—", "Thin layer on the wound", "At each dressing change", "10 days"),
     _row("Protein supplement powder", "—", "1 scoop in milk or water", "Once daily", "21 days")],
]
RX3_ROWS = RX3_SETS[0]  # the first list (kept for callers that need one example)


def rx3_rows_for(patient, wound):
    """The demonstration list for this wound: wounds are numbered by when they were registered, so each of a patient's
    wounds gets a different list (up to six) and keeps the same one in every report."""
    ids = sorted(w.id for w in (patient.wounds if patient is not None else [])) or [getattr(wound, "id", 0)]
    pos = ids.index(wound.id) if wound is not None and wound.id in ids else 0
    return [dict(r) for r in RX3_SETS[pos % len(RX3_SETS)]]


RX3_NOTE = "Demo report – not a real prescription. Take medicines only as prescribed by your own doctor."


def report_section(patient, wound):
    """What a newly generated report freezes for its "Demo Prescription – For Demonstration Only" section: the
    prescription-style demo with placeholder entries. Patient name, wound and date come from the report itself.
    Never mixed into the patient's real medication records. (Reports generated with the earlier guidance layout
    keep it: their snapshot has "guidance" instead of "format": 2.)"""
    return {"title": RX3_TITLE, "format": 3, "heading": RX3_HEADING, "intro": "",
            "items": rx3_rows_for(patient, wound),
            "instructions": list(RX_INSTRUCTIONS), "demo_note": RX3_NOTE,
            "is_real_prescription": False}


def demos_for(patient, wound=None):
    """The patient's demo prescriptions, newest first; for a wound, those linked to it or to no wound."""
    if patient is None:
        return []
    q = DemoPrescription.query.filter_by(patient_id=patient.id)
    if wound is not None:
        q = q.filter((DemoPrescription.wound_id == wound.id) | (DemoPrescription.wound_id.is_(None)))
    return q.order_by(DemoPrescription.created_at.desc(), DemoPrescription.id.desc()).all()


def demo_json(d):
    return {"id": d.id, "label": DEMO_LABEL, "purpose": DEMO_PURPOSE, "note": DEMO_NOTE,
            "added_on": d.created_at.date().isoformat() if d.created_at else None,
            "wound": d.wound.label if d.wound else "not linked to a wound", "items": d.item_list,
            "is_real_prescription": False, "prescriber": "none – synthetic demo data"}


def snapshot(patient, wound):
    """What a newly generated report freezes: the latest demo for this wound (or None)."""
    ds = demos_for(patient, wound)
    return demo_json(ds[0]) if ds else None


def add(patient, wound, user_id):
    d = DemoPrescription(patient_id=patient.id, wound_id=wound.id if wound else None,
                         items=json.dumps(DEMO_ITEMS, ensure_ascii=False), created_by=user_id)
    db.session.add(d)
    return d


def text_block(demo):
    """Plain-text version (used when the chatbot's own answer can't be used)."""
    lines = [f"**{demo['label']}**", demo["purpose"]]
    for i in demo["items"]:
        lines.append(f"- {i['item']}: {i['how_often']}; {i['duration']}. Dose: {i['dose']}.")
    lines.append(demo["note"])
    return "\n".join(lines)
