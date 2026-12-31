"""Scan management: excluding a photo from healing tracking, restoring it, and the photo-deletion policy.

Excluding is a reversible flag on the scan. Nothing about the photo changes: the original image, its
capture and upload dates, the measurement, the AI analysis and the analysis history all stay exactly as
they were. An excluded photo is simply not used by any progress calculation (graph, initial/latest area,
area change, healing rate, automatic comparisons, report measurements). It is not zero and it is not a gap
to be filled in; restoring it makes it eligible again only if it already holds a valid measurement.
"""
import json
from datetime import datetime

from . import db
from .models import MedicalReport, ScanTrackingEvent

EXCLUDE, RESTORE = "exclude", "restore"


def set_tracking(scan, action, user_id):
    """Exclude a main photo from healing tracking, or restore it. Returns (changed, error).

    Repeating the same action is a no-op (changed=False) so a double click never writes two audit rows.
    The caller commits.
    """
    if action not in (EXCLUDE, RESTORE):
        return False, "Unknown action."
    if scan.parent_id:
        return False, "Extra views of a check-in are never used for tracking; manage the main photo instead."
    want = action == EXCLUDE
    if bool(scan.excluded_from_tracking) == want:
        return False, None
    scan.excluded_from_tracking = want
    scan.excluded_at = datetime.now() if want else None
    scan.excluded_by = user_id if want else None
    db.session.add(ScanTrackingEvent(scan_id=scan.id, user_id=user_id, action="excluded" if want else "restored"))
    return True, None


def deletion_block(scan):
    """Why this photo may not be deleted by the patient, or None when deletion is allowed.

    Retention policy: a photo that a clinician has acted on is part of the clinical record and stays.
    That is a clinician closure decision on the photo (confirmed or not confirmed), or a medical report
    that a clinician reviewed and that includes the photo. Generated reports keep their own frozen copy,
    so deleting a photo never changes an earlier report.
    """
    main = scan.parent or scan
    a = main.assessment
    if a and a.closure_status in ("confirmed", "not-confirmed"):
        return ("A clinician has recorded a closure decision on this photo, so it is part of your clinical "
                "record and can't be deleted here.")
    reviewed = MedicalReport.query.filter_by(wound_id=main.wound_id, review_status="reviewed").all()
    for r in reviewed:
        try:
            ids = {p.get("scan_id") for p in json.loads(r.snapshot).get("photos", [])}
        except (ValueError, AttributeError):
            continue
        if main.id in ids:
            return (f"This photo is part of report {r.report_no}, which a clinician has reviewed, so it is kept "
                    "as part of your clinical record.")
    return None
