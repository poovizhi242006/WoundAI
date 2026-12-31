"""Deleting one wound photograph: only that photo and its analysis go; everything else stays."""
import json
import os
import re
import tempfile
from io import BytesIO

import cv2
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app import create_app, db
from app.models import Scan, Wound
from scripts.synthetic import synthetic_wound


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="")


def signup(app, email):
    c = app.test_client()
    c.post("/register", data=dict(name="Pat", email=email, password="password1"))
    r = c.post("/my/profile", data=dict(action="wound", location="Left heel", etiology=""))
    return c, int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))


def jpg(size, seed):
    img, _ = synthetic_wound(size, 60, seed=seed)
    return BytesIO(cv2.imencode(".jpg", img)[1].tobytes())


def upload(c, wid, size, seed, day, extra=0):
    files = [(jpg(size, seed), "a.jpg")] + [(jpg(size, seed + 10 + i), f"v{i}.jpg") for i in range(extra)]
    marks = [dict(roi=None, ppc=60, calibrated=True) for _ in files]
    r = c.post(f"/my/upload?wound={wid}", data=dict(image=files, px_per_cm="60", calibrated="1", taken_at=f"2026-11-{day:02d}T09:00",
                                                    photo_marks=json.dumps(marks)), content_type="multipart/form-data")
    assert r.status_code == 302


def photo_paths(app, scan_id):
    with app.app_context():
        s = db.session.get(Scan, scan_id)
        return [os.path.join(app.config["UPLOAD_FOLDER"], p) for p in (s.image_path, s.mask_path, s.overlay_path)]


def main_ids(app, wid):
    with app.app_context():
        return [s.id for s in db.session.get(Wound, wid).scans]


def trend_points(page):
    m = re.search(r'<script type="application/json" id="mwdTrend">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))["series"] if m else []


def test_delete_second_photo_only(app):
    c, wid = signup(app, "a@x.io")
    for i, (size, day) in enumerate(((9.0, 1), (7.0, 8), (5.0, 15))):
        upload(c, wid, size, seed=i, day=day)
    first, second, third = main_ids(app, wid)
    keep_files = photo_paths(app, first) + photo_paths(app, third)
    gone_files = photo_paths(app, second)
    page = c.get(f"/my/wounds/{wid}").get_data(as_text=True)
    assert len(trend_points(page)) == 3 and f"/my/scans/{second}/delete" in page   # menu offers delete

    r = c.post(f"/my/scans/{second}/delete")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/my/wounds/{wid}")
    assert main_ids(app, wid) == [first, third]                          # only the selected photo went
    assert not any(os.path.exists(f) for f in gone_files)                 # with its stored files
    assert all(os.path.exists(f) for f in keep_files)                     # others untouched
    with app.app_context():
        assert db.session.get(Wound, wid) is not None                    # the wound record stays
        assert db.session.get(Scan, second) is None                      # no orphaned analysis row

    page = c.get(f"/my/wounds/{wid}").get_data(as_text=True)
    assert "Photograph deleted" in page
    pts = trend_points(page)
    assert [p["scan_id"] for p in pts] == [first, third]                  # graph recomputed from what remains
    assert page.count('class="hist-when"') == 2                           # measurement history refreshed
    assert f"/my/scans/{second}" not in page
    assert c.get(f"/my/scans/{second}").status_code == 404


def test_deleting_the_last_photo_keeps_the_wound(app):
    c, wid = signup(app, "b@x.io")
    upload(c, wid, 6.0, seed=1, day=1)
    (only,) = main_ids(app, wid)
    c.post(f"/my/scans/{only}/delete")
    assert main_ids(app, wid) == []
    page = c.get(f"/my/wounds/{wid}").get_data(as_text=True)
    assert "No photographs yet" in page                                     # wound page still works


def test_main_photo_hands_check_in_to_its_extra_view(app):
    c, wid = signup(app, "c@x.io")
    upload(c, wid, 6.0, seed=1, day=1, extra=2)                             # one check-in, three photos
    (main,) = main_ids(app, wid)
    with app.app_context():
        views = [v.id for v in db.session.get(Scan, main).views]
    c.post(f"/my/scans/{main}/delete")
    assert main_ids(app, wid) == [views[0]]                                 # next photo is now the main one
    with app.app_context():
        heir = db.session.get(Scan, views[0])
        assert [v.id for v in heir.views] == views[1:]                     # the other view is still kept
        assert db.session.get(Scan, main) is None


def test_cancel_or_get_never_deletes(app):
    c, wid = signup(app, "d@x.io")
    upload(c, wid, 6.0, seed=1, day=1)
    (sid,) = main_ids(app, wid)
    assert c.get(f"/my/scans/{sid}/delete").status_code == 405             # a link or prefetch can't delete
    page = c.get(f"/my/wounds/{wid}").get_data(as_text=True)               # opening the menu/dialog is client-side only
    assert "Delete Wound Photograph?" in page and "This action cannot be undone." in page
    assert main_ids(app, wid) == [sid]


def test_failure_changes_nothing_and_retry_works(app, monkeypatch):
    c, wid = signup(app, "e@x.io")
    upload(c, wid, 6.0, seed=1, day=1)
    upload(c, wid, 5.0, seed=2, day=8)
    first, second = main_ids(app, wid)
    files = photo_paths(app, second)

    real_commit = db.session.commit
    calls = {"n": 0}

    def failing_commit():
        calls["n"] += 1
        raise SQLAlchemyError("disk full")

    monkeypatch.setattr(db.session, "commit", failing_commit)
    r = c.post(f"/my/scans/{second}/delete", follow_redirects=True)
    assert calls["n"] == 1 and "couldn&#39;t delete that photograph" in r.get_data(as_text=True)
    monkeypatch.setattr(db.session, "commit", real_commit)
    assert main_ids(app, wid) == [first, second]                            # nothing changed
    assert all(os.path.exists(f) for f in files)                            # files untouched on failure

    c.post(f"/my/scans/{second}/delete")                                   # retry
    assert main_ids(app, wid) == [first]


def test_other_patient_cannot_delete_or_download(app):
    owner, wid = signup(app, "f@x.io")
    upload(owner, wid, 6.0, seed=1, day=1)
    (sid,) = main_ids(app, wid)
    other, _ = signup(app, "g@x.io")
    assert other.post(f"/my/scans/{sid}/delete").status_code == 404
    assert other.get(f"/scans/{sid}/file/image?download=1").status_code == 404
    assert main_ids(app, wid) == [sid] and all(os.path.exists(f) for f in photo_paths(app, sid))


def test_download_is_an_attachment(app):
    c, wid = signup(app, "h@x.io")
    upload(c, wid, 6.0, seed=1, day=1)
    (sid,) = main_ids(app, wid)
    r = c.get(f"/scans/{sid}/file/image?download=1")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert f"W-{wid:04d}_2026-11-01_0900_photo{sid}.jpg" in r.headers["Content-Disposition"]
