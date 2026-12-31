import os
import tempfile
from io import BytesIO

import cv2
import pytest

from app import create_app
from app.models import Patient, Scan, User
from scripts.synthetic import synthetic_wound


@pytest.fixture
def ctx():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    return app, app.test_client(), tmp


def _photo(area, seed):
    img, _ = synthetic_wound(area, 60, seed=seed)
    return BytesIO(cv2.imencode(".jpg", img)[1].tobytes())


def test_patient_full_journey(ctx):
    app, c, tmp = ctx
    # register -> patient by default -> onboarding
    r = c.post("/register", data=dict(name="Asha Rao", email="asha@x.io", password="password1"))
    assert c.get("/").headers["Location"].endswith("/my/")
    # first-time patient: the dashboard shows the onboarding once; afterwards it is an overview
    assert c.get("/my/").headers["Location"].endswith("/my/welcome")
    assert "Set up your healing tracker" in c.get("/my/welcome").get_data(as_text=True)
    home = c.get("/my/"); assert home.status_code == 200 and "Your Wound Journey Starts Here" in home.get_data(as_text=True)
    r = c.post("/my/welcome", data=dict(name="Asha Rao", location="Right heel", etiology="Diabetic foot ulcer",
                                         scaffold_start="2026-01-01", diabetic="on"))
    assert r.headers["Location"].endswith("/my/upload")
    with app.app_context():
        u = User.query.filter_by(email="asha@x.io").one()
        assert u.role == "patient"
        p = Patient.query.filter_by(doctor_id=u.id).one()
        assert p.wounds[0].location == "Right heel" and len(p.wounds[0].treatments) == 1

    # empty dashboard prompts the first upload
    home = c.get("/my/").get_data(as_text=True); assert "Capture Your Baseline Photo" in home and "Upload Baseline Photo" in home and "right heel wound" in home

    # three weekly uploads, the first one calibrated
    for i, (a, day) in enumerate([(9.0, 1), (7.0, 8), (5.0, 15)]):
        r = c.post("/my/upload", data=dict(image=(_photo(a, 30 + i), "w.jpg"), px_per_cm="60",
                                           calibrated="1" if i == 0 else "0", taken_at=f"2026-01-{day:02d}T09:00"),
                   content_type="multipart/form-data")
        assert "/my/scans/" in r.headers["Location"]
    with app.app_context():
        scans = Scan.query.order_by(Scan.taken_at).all()
        assert [s.calibrated for s in scans] == [True, False, False]
        assert scans[0].area_cm2 == pytest.approx(9.0, rel=0.12)

    html = c.get("/my/").get_data(as_text=True)
    # latest photo has no ruler line: measurements shown, but no healing percentage
    assert "smaller since week 1" not in html and "Visual progress tracked" in html and "Physical measurement unavailable" in html
    prog = c.get("/my/timeline").get_data(as_text=True)
    assert "Compare check-ins" in prog and "Photo timeline" in prog and "Healing timeline" in prog
    # only one ruler-calibrated photo: no graph and no initial-vs-latest difference (never compares estimates)
    assert "One valid measurement so far" not in prog and "smaller than week 1" not in prog
    assert "are not plotted" not in prog and "Needs two valid measurements" not in prog
    # a calibrated 4th photo makes baseline and latest comparable
    c.post("/my/upload", data=dict(image=(_photo(4.0, 40), "w.jpg"), px_per_cm="60", calibrated="1",
                                   taken_at="2026-01-22T09:00"), content_type="multipart/form-data")
    html = c.get("/my/").get_data(as_text=True)
    assert "smaller since week 1" in html and "Not comparable" not in html
    page = c.get("/my/scans/3").get_data(as_text=True)
    assert "Isolated" in page and "Your photo results" in page and "Week 3 · photo taken" in page
    for kind in ("isolated", "crop", "zoom", "tissuezoom", "overlay", "mask"):
        r = c.get(f"/scans/3/file/{kind}")
        assert r.status_code == 200 and r.data[:2] in (b"\xff\xd8", b"\x89P")
    assert os.path.exists(os.path.join(tmp, "1")) and any(f.endswith("_isolated.jpg") for f in os.listdir(os.path.join(tmp, "1")))
    assert c.get("/my/timeline").status_code == 200
    prof = c.get("/my/profile").get_data(as_text=True)
    assert "My Profile" in prof and "About you" in prof
    c.post("/my/profile", data=dict(action="profile", name="Asha R", dob="1970-05-01", sex="Female", diabetic="on"))
    with app.app_context():
        p = Patient.query.filter_by(name="Asha R").one()
        assert p.sex == "Female" and p.diabetic and p.dob.year == 1970
        assert User.query.filter_by(email="asha@x.io").one().name == "Asha R"
    assert c.get("/wounds/1/report").status_code == 200
    # clinician URLs bounce patients back to the portal
    assert c.get("/scans/3").headers["Location"].endswith("/my/scans/3")
    assert "/my/" in c.get("/wounds/1").headers["Location"]

    # dressing log from the portal returns to the timeline
    r = c.post("/wounds/1/treatments", data=dict(applied_on="2026-01-08", event="reapplication", next="/my/timeline"))
    assert r.headers["Location"].endswith("/my/timeline")

    # another patient cannot see Asha's scans
    c.post("/logout")
    c.post("/register", data=dict(name="Ben", email="ben@x.io", password="password1"))
    c.post("/my/welcome", data=dict(name="Ben", location="Left ankle"))
    assert c.get("/my/scans/1").status_code == 404
    assert c.get("/scans/1/file/image").status_code == 404


def test_clinician_skips_portal(ctx):
    _, c, _ = ctx
    c.post("/register", data=dict(name="Dr X", email="x@x.io", password="password1", role="doctor"))
    assert c.get("/").status_code == 200
    assert c.get("/my/").headers["Location"].endswith("/")


def test_welcome_with_first_photo(ctx):
    app, c, _ = ctx
    c.post("/register", data=dict(name="Cara", email="cara@x.io", password="password1"))
    page = c.get("/my/welcome").get_data(as_text=True)
    assert "First wound photo" in page and 'name="image"' in page and "About you" not in page
    r = c.post("/my/welcome", data=dict(name="Cara", location="Left shin", image=(_photo(6.0, 41), "w.jpg"),
                                         px_per_cm="60", calibrated="1"), content_type="multipart/form-data")
    assert "/my/scans/" in r.headers["Location"]
    with app.app_context():
        s = Scan.query.one()
        assert s.calibrated and s.area_cm2 == pytest.approx(6.0, rel=0.12)
    assert "Week 1 · photo taken" in c.get(r.headers["Location"]).get_data(as_text=True)


def test_welcome_without_photo_goes_to_upload(ctx):
    _, c, _ = ctx
    c.post("/register", data=dict(name="Dev", email="dev@x.io", password="password1"))
    r = c.post("/my/welcome", data=dict(name="Dev", location="Right foot"), content_type="multipart/form-data")
    assert r.headers["Location"].endswith("/my/upload")


def test_profile_available_before_wound_setup(ctx):
    app, c, _ = ctx
    c.post("/register", data=dict(name="Eli", email="eli@x.io", password="password1"))
    page = c.get("/my/welcome").get_data(as_text=True)
    assert "My Profile" in page and "My Dashboard" in page  # sidebar panels shown during setup
    r = c.get("/my/profile")
    assert r.status_code == 200 and "About you" in r.get_data(as_text=True)
    c.post("/my/profile", data=dict(action="profile", name="Eli K", sex="Male"))
    with app.app_context():
        assert Patient.query.filter_by(name="Eli K").one().sex == "Male"
    # completing setup afterwards reuses the same patient record
    c.post("/my/welcome", data=dict(location="Left foot"), content_type="multipart/form-data")
    with app.app_context():
        assert Patient.query.count() == 1 and len(Patient.query.one().wounds) == 1


def test_multi_photo_checkin(ctx):
    """Up to 5 photos per check-in: first is the main scan, the rest are extra views."""
    import json

    app, c, tmp = ctx
    c.post("/register", data=dict(name="Dev", email="dev@x.io", password="password1"))
    c.post("/my/welcome", data=dict(location="Left heel"))
    marks = json.dumps([{"roi": None, "ppc": 60, "calibrated": True},
                        {"roi": None, "ppc": 60, "calibrated": True},
                        {"roi": None, "ppc": None, "calibrated": False}])
    r = c.post("/my/upload", data=dict(image=[(_photo(5.0, 51), "a.jpg"), (_photo(5.0, 52), "b.jpg"),
                                              (_photo(5.0, 53), "c.jpg")],
                                       px_per_cm="60", photo_marks=marks), content_type="multipart/form-data")
    loc = r.headers["Location"]
    assert "/my/scans/" in loc
    with app.app_context():
        main = Scan.query.filter_by(parent_id=None).one()
        assert len(main.views) == 2 and main.calibrated and not main.views[1].calibrated
        assert len(main.wound.scans) == 1 and len(main.wound.all_scans) == 3  # progress counts one per check-in
        view_id, main_id = main.views[0].id, main.id
    page = c.get(loc).get_data(as_text=True)
    assert "Photos from this check-in" in page and "Photos agree" in page
    assert c.get(f"/my/scans/{view_id}").headers["Location"].endswith(f"/my/scans/{main_id}")
    # more than 5 photos is refused
    r = c.post("/my/upload", data=dict(image=[(_photo(5.0, 60 + i), f"{i}.jpg") for i in range(6)]),
               content_type="multipart/form-data", follow_redirects=True)
    assert "at most 5 photos" in r.get_data(as_text=True)
    # deleting the check-in removes every photo and its files
    c.post(f"/scans/{main_id}/delete")
    with app.app_context():
        assert Scan.query.count() == 0
    assert not any(f.endswith(".jpg") for _, _, fs in os.walk(tmp) for f in fs)
