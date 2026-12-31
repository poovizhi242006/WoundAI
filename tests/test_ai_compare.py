"""The AI review of a new photo is made with the previous analysed photo of the same wound (by capture date):
that photo is sent with it, the comparison is stored with which photo it was made against, and healing
claims are removed. The AI model is faked here; this checks the data flow, not the model's judgement.
"""
import json
import os
import tempfile

import pytest

from app import ai, create_app, db
from app.models import Scan
from tests.test_healing_progress import photo, sid_of, upload
from tests.test_tracking import signup

COMPARISON = {
    "previous_photo_date": "made up by the model",
    "visible_changes": ["The wound bed looks redder than before.", "The wound is healing well."],
    "patient_summary": "Your wound looks a bit different in colour. It is getting smaller.",
    "limitations": ["different lighting"],
}


def _review(with_comparison):
    out = {"summary": "Red wound bed.", "patient_summary": "Your wound bed is mostly red.", "infection_risk": "low",
           "segmentation_check": {"outline_accurate": True, "comment": "ok"}, "patient_tips": [], "red_flags": []}
    out["comparison_with_previous"] = dict(COMPARISON) if with_comparison else None
    return out


@pytest.fixture()
def ai_app(monkeypatch):
    sent = []

    def fake_chat(messages, **kw):
        parts = messages[-1]["content"]
        n_images = sum(1 for p in parts if p.get("type") == "image_url")
        prompt = next(p["text"] for p in parts if p.get("type") == "text")
        sent.append(dict(images=n_images, prompt=prompt))
        return json.dumps(_review(with_comparison=n_images == 3)), "test/model"

    monkeypatch.setattr(ai, "_chat", fake_chat)
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="test-key", REPORT_PDF_CORE_FONTS=True)
    return app, sent


def test_new_photo_is_reviewed_against_the_previous_photo(ai_app):
    app, sent = ai_app
    c, wid = signup(app, "aicmp@x.org")
    first = sid_of(upload(c, wid, photo(6.0), "2026-11-01T09:00"))
    assert c.post(f"/scans/{first}/ai").status_code == 200
    assert sent[-1]["images"] == 2 and '"previous_photo": {' not in sent[-1]["prompt"]  # nothing earlier
    with app.app_context():
        assert db.session.get(Scan, first).ai["comparison_with_previous"] is None

    second = sid_of(upload(c, wid, photo(5.0), "2026-11-08T09:00"))
    assert c.post(f"/scans/{second}/ai").status_code == 200
    req = sent[-1]
    assert req["images"] == 3                                   # this photo, its outline, the earlier photo
    assert '"previous_photo": {' in req["prompt"] and '"automatic_comparison": [' in req["prompt"]
    assert "2026-11-01" in req["prompt"]                        # the earlier photo's own capture date
    with app.app_context():
        cw = db.session.get(Scan, second).ai["comparison_with_previous"]
        assert cw["previous_scan_id"] == first and cw["previous_photo_date"] == "2026-11-01"
        assert cw["visible_changes"] == ["The wound bed looks redder than before."]   # healing claim dropped
        assert cw["patient_summary"] == "Your wound looks a bit different in colour."  # "getting smaller" dropped

    page = c.get(f"/my/scans/{second}").get_data(as_text=True)
    assert 'id="aiCompare"' in page and "Compared with your photo from 01 Nov 2026" in page
    assert "The wound bed looks redder than before." in page and "healing well" not in page

    # a third photo is compared with the second (the latest earlier one), not with the first
    third = sid_of(upload(c, wid, photo(4.0), "2026-11-15T09:00"))
    assert c.post(f"/scans/{third}/ai").status_code == 200
    with app.app_context():
        assert db.session.get(Scan, third).ai["comparison_with_previous"]["previous_scan_id"] == second
    assert "2026-11-08" in sent[-1]["prompt"]


def test_stale_comparison_is_not_shown_for_a_different_previous_photo(ai_app):
    app, _ = ai_app
    c, wid = signup(app, "stale@x.org")
    first = sid_of(upload(c, wid, photo(6.0), "2026-11-01T09:00"))
    third = sid_of(upload(c, wid, photo(4.0), "2026-11-15T09:00"))
    assert c.post(f"/scans/{third}/ai").status_code == 200       # compared with the 1 Nov photo
    sid_of(upload(c, wid, photo(5.0), "2026-11-08T09:00"))       # an older photo added afterwards
    page = c.get(f"/my/scans/{third}").get_data(as_text=True)
    # the stored comparison was made against another photo: not shown, a re-run is offered instead
    assert 'id="aiCompare"' not in page and "Choose “Re-run” to add the comparison" in page
    with app.app_context():
        assert db.session.get(Scan, third).ai["comparison_with_previous"]["previous_scan_id"] == first
