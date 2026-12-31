"""My Wounds: list + details show only the signed-in patient's own records, calibrated-only measurements, safe status changes."""
import os
import re
import tempfile
from io import BytesIO

import cv2
import pytest

from app import create_app
from app.models import Wound, db
from scripts.synthetic import synthetic_wound


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="")


def signup(app, name, email):
    c = app.test_client()
    c.post("/register", data=dict(name=name, email=email, password="password1"))
    return c


def upload(c, wound_id, calibrated, seed=3, size=6.0):
    img, _ = synthetic_wound(size, 60, seed=seed)
    data = dict(image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"), px_per_cm="60")
    if calibrated:
        data["calibrated"] = "1"
    r = c.post(f"/my/upload?wound={wound_id}", data=data, content_type="multipart/form-data")
    assert r.status_code in (200, 302)


def add_wound(c, location):
    r = c.post("/my/profile", data=dict(action="wound", location=location, etiology=""))
    assert r.status_code == 302
    return int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def test_empty_state_and_add_wound_uses_existing_flow(app):
    c = signup(app, "Ria", "ria@x.io")
    page = c.get("/my/wounds").get_data(as_text=True)
    assert "Your Wound Records Start Here" in page and "Add Your First Wound" in page
    assert 'action="/my/profile"' in page and 'name="action" value="wound"' in page  # reuses the existing registration
    assert "data-open-add" in page                                                     # header button kept as well


def test_list_shows_own_wounds_with_real_counts(app):
    c = signup(app, "Ria", "ria@x.io")
    a = add_wound(c, "Left heel")
    b = add_wound(c, "Right shin")
    upload(c, a, calibrated=True)
    upload(c, b, calibrated=False)                       # uncalibrated: no area may be shown
    page = c.get("/my/wounds").get_data(as_text=True)
    assert "W-%04d" % a in page and "W-%04d" % b in page
    assert page.count('class="mw-card"') == 2
    assert "No ruler-calibrated measurement" in page    # wound b: not available, not zero
    assert re.search(r"Registered wounds</span><b>2<", page) and re.search(r"Photographs uploaded</span><b>2<", page)
    for path in (f"/my/wounds/{a}", f"/my/upload?wound={a}", f"/my/timeline?wound={a}", f"/my/treatments?wound={a}"):
        assert path in page                              # quick actions keep the wound id


def test_detail_page_and_calibration_rule(app):
    c = signup(app, "Ria", "ria@x.io")
    w = add_wound(c, "Left heel")
    page = c.get(f"/my/wounds/{w}").get_data(as_text=True)
    assert "No photographs yet" in page and "No calibrated measurements yet" in page
    upload(c, w, calibrated=True, seed=3, size=6.0)
    upload(c, w, calibrated=False, seed=4, size=5.0)
    page = c.get(f"/my/wounds/{w}").get_data(as_text=True)
    assert "Wound information" in page and "Photograph timeline" in page and "Measurement history" in page
    assert "Not reliable · no ruler" in page             # the uncalibrated check-in has no area
    assert 'id="mwdTrend"' not in page                   # one calibrated point: no trend line is drawn
    assert "One calibrated measurement so far" in page
    upload(c, w, calibrated=True, seed=5, size=4.0)
    page = c.get(f"/my/wounds/{w}").get_data(as_text=True)
    assert 'id="mwdTrend"' in page and "Initial · " in page and "not proof of healing" in page
    assert "1 check-in is not plotted" in page


def test_other_patients_wound_is_404(app):
    owner = signup(app, "Ria", "ria@x.io")
    w = add_wound(owner, "Left heel")
    other = signup(app, "Sam", "sam@x.io")
    add_wound(other, "Right hand")
    assert other.get(f"/my/wounds/{w}").status_code == 404
    assert other.post(f"/my/wounds/{w}/status", data=dict(status="healed")).status_code == 404
    assert "W-%04d" % w not in other.get("/my/wounds").get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Wound, w).status == "active"


def test_close_and_reopen_never_deletes(app):
    c = signup(app, "Ria", "ria@x.io")
    w = add_wound(c, "Left heel")
    upload(c, w, calibrated=True)
    assert c.post(f"/my/wounds/{w}/status", data=dict(status="deleted")).status_code == 400
    r = c.post(f"/my/wounds/{w}/status", data=dict(status="healed"))
    assert r.status_code == 302
    page = c.get("/my/wounds").get_data(as_text=True)
    assert re.search(r"Closed wounds</span><b>1<", page) and "W-%04d" % w in page
    with app.app_context():
        wound = db.session.get(Wound, w)
        assert wound.status == "healed" and len(wound.scans) == 1
    c.post(f"/my/wounds/{w}/status", data=dict(status="active"))
    with app.app_context():
        assert db.session.get(Wound, w).status == "active"


def test_patient_can_delete_a_wound_record(app):
    c = signup(app, "Ria", "ria@x.io")
    a = add_wound(c, "Left ankle")
    b = add_wound(c, "Left ankle")                        # a duplicate the patient wants to remove
    upload(c, b, calibrated=True)
    page = c.get("/my/wounds").get_data(as_text=True)
    assert f"/my/wounds/{b}/delete" in page and "Delete Wound Record?" in page   # menu + confirmation dialog
    assert "This also deletes 1 photo" in page
    with app.app_context():
        files = [os.path.join(app.config["UPLOAD_FOLDER"], p) for s in db.session.get(Wound, b).all_scans
                 for p in (s.image_path, s.mask_path, s.overlay_path)]
    assert c.get(f"/my/wounds/{b}/delete").status_code == 405  # a link can't delete; only the dialog's form
    r = c.post(f"/my/wounds/{b}/delete")
    assert r.status_code == 302 and r.headers["Location"].endswith("/my/wounds")
    with app.app_context():
        assert db.session.get(Wound, b) is None and db.session.get(Wound, a) is not None
        from app.models import Scan
        assert Scan.query.filter_by(wound_id=b).count() == 0   # no orphaned photos or analysis
    assert not any(os.path.exists(f) for f in files)
    page = c.get("/my/wounds").get_data(as_text=True)
    assert "and its photos were deleted" in page and page.count('class="mw-card"') == 1
    c.post(f"/my/wounds/{a}/delete")                         # last one: back to the empty state
    assert "Your Wound Records Start Here" in c.get("/my/wounds").get_data(as_text=True)


def test_other_patient_cannot_delete_a_wound(app):
    owner = signup(app, "Ria", "ria@x.io")
    w = add_wound(owner, "Left heel")
    other = signup(app, "Sam", "sam@x.io")
    assert other.post(f"/my/wounds/{w}/delete").status_code == 404
    with app.app_context():
        assert db.session.get(Wound, w) is not None
