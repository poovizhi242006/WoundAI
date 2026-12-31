"""Simplified patient journey: upload a photo, automatic quality check and detection, plain results.

Covers the one-step upload page (optional tools folded away), the result summary for a calibrated, an
uncalibrated and a failed photo (exact "no verified scale" wording, no cm² without a confirmed scale, nothing
stored as 0 cm²), the folded / opened correction tools, plain-language failure reasons, comparison with the
previous photo of the same wound, and that clinicians keep the full tools. Photos are synthetic scenes.
"""
import re

import numpy as np

from app import db
from app.analysis.plain import PLAIN_REASONS, plain_review_message
from app.analysis.segmentation import REVIEW_REASONS
from app.models import Scan
from tests.test_healing_progress import PPC, photo, upload
from tests.test_tracking import app  # noqa: F401  (fixture)

UNAVAILABLE = "Physical measurement unavailable – no verified scale detected."


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&#39;", "'")


def summary(html):
    """Only the result summary card."""
    i = html.index('id="summary"')
    return text(html[i: html.index("</section>", i)])


def patient(app):
    c = app.test_client()
    c.post("/register", data=dict(name="Priya Raman", email="p@x.org", password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Right heel", etiology=""))
    return c, int(r.headers["Location"].split("wound=")[1].split("&")[0])


def result(c, r):
    loc = r.headers["Location"]
    return int(loc.rsplit("/", 1)[1]), c.get(loc).get_data(as_text=True)


def test_upload_page_is_one_simple_step(app):
    c, wid = patient(app)
    html = c.get(f"/my/upload?wound={wid}").get_data(as_text=True)
    assert 'class="steps three"' in html and "Add your photo" in html and "Photo check" in html and "See your results" in html
    assert "Upload and analyse" in html and "Looking at your photo" in html and "Checking the photo quality" in html
    adv = html[html.index('<details class="up-advanced" id="advTools">'): html.index("</details>", html.index('id="advTools"'))]
    assert "Box the wound" in adv and "Mark ruler" in adv and "<details" in adv and " open" not in adv.split(">")[0]
    assert "Calibrate" not in text(html[html.index('id="steps"'): html.index("</ol>")])


def test_calibrated_photo_shows_its_size_and_folds_the_outline_tools(app):
    c, wid = patient(app)
    sid, html = result(c, upload(c, wid, photo(6.0, ruler=True), "2026-12-01T09:00", ppc=PPC, source="manual-ruler"))
    s = summary(html)
    assert "Wound found" in s and "Found automatically" in s and "confidence" in s and "cm²" in s
    assert UNAVAILABLE not in s and "Photo quality" in s and "not a diagnosis" in s
    assert '<details class="card trk-fix fold" id="correct" data-correct>' in html        # folded, closed
    assert '<section class="card scale-card" id="scale"' in html                         # confirmed size stays visible


def test_uncalibrated_photo_gives_no_cm2_and_the_exact_message(app):
    c, wid = patient(app)
    upload(c, wid, photo(6.0, ruler=True), "2026-12-01T09:00", ppc=PPC, source="manual-ruler")
    sid, html = result(c, upload(c, wid, photo(4.5), "2026-12-08T09:00"))
    s = summary(html)
    assert UNAVAILABLE in s and "cm²" not in s and "Add a ruler scale" in s
    assert "Compared with earlier photos" in s and "first photo" not in s                 # compared with scan 1
    assert '<details class="card scale-card fold" id="scale"' in html and '<details class="card trk-fix fold" id="correct" data-correct>' in html
    with app.app_context():
        s2 = db.session.get(Scan, sid)
        assert not s2.calibrated and not s2.measured                                       # no assumed-scale size


def test_failed_detection_explains_simply_opens_recovery_and_stores_no_area(app):
    c, wid = patient(app)
    sid, html = result(c, upload(c, wid, np.full((600, 800, 3), (40, 40, 40), np.uint8), "2026-12-12T09:00"))
    s = summary(html)
    assert "We couldn't outline the wound" in s and PLAIN_REASONS["no-skin"] in s
    assert "Show us where the wound is" in s and "Take a new photo" in s and "not counted as a healed wound" in s
    assert 'data-correct open>' in html                                                   # recovery tool opened
    with app.app_context():
        sc = db.session.get(Scan, sid)
        assert sc.area_cm2 is None and sc.method.startswith("needs-review")              # never 0 cm²


def test_every_failure_reason_has_simple_wording():
    assert set(PLAIN_REASONS) == set(REVIEW_REASONS)
    assert plain_review_message("opencv-auto") is None
    assert plain_review_message("needs-review:unknown-key") == PLAIN_REASONS["low-confidence"]
    for words in PLAIN_REASONS.values():
        assert not re.search(r"segment|confidence|validation|calibrat|threshold", words, re.I)


def test_clinicians_keep_the_full_tools(app):
    c, wid = patient(app)
    sid, _ = result(c, upload(c, wid, photo(4.5), "2026-12-08T09:00"))
    from flask import render_template_string  # render the shared panel as a clinician sees it
    from flask_login import login_user

    from app.models import User

    with app.test_request_context():
        u = User.query.filter_by(email="p@x.org").first()
        u.role = "doctor"
        login_user(u)
        scan = db.session.get(Scan, sid)
        html = render_template_string('{% set back = "/x" %}{% set tracking = None %}{% include "_tracking.html" %}', scan=scan)
        assert '<section class="card scale-card" id="scale"' in html and '<section class="card trk-fix" id="correct"' in html
        db.session.rollback()
