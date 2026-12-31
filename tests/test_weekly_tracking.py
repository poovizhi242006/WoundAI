"""Weekly photos of one wound, end to end: every upload is analysed and compared automatically, stays with the
selected wound, and updates Healing Progress (graph, visual progress) and new reports, with no extra steps.
A photo the app cannot match to the previous one is asked about ("Is this your ... wound?"), never silently
treated as matched. Photos are synthetic scenes (tests/scenes.py): this checks the workflow, not clinical accuracy.
"""
import re

from app import db
from app.models import MedicalReport, Scan, Wound
from tests.test_healing_progress import PPC, photo, sid_of, upload
from tests.test_tracking import add_wound, app, chart, signup  # noqa: F401  (fixture + helpers)

# week -> (true wound area in cm², ruler in the photo?)
WEEKS = [(6.0, True), (5.4, False), (4.8, True), (4.1, False), (3.5, True)]


def _when(week):
    return f"2026-11-{1 + 7 * (week - 1):02d}T09:00"


def _report(c, app, wid):
    r = c.post("/my/reports/generate", data=dict(wound_id=wid))
    assert r.status_code == 302
    with app.app_context():
        rep = MedicalReport.query.filter_by(wound_id=wid).order_by(MedicalReport.id.desc()).first()
        return rep.data


def test_five_weekly_photos_update_everything_automatically(app):
    c, wid = signup(app, "weekly@x.org", location="Right heel")
    ids, stored = [], {}
    for week, (area, ruler) in enumerate(WEEKS, start=1):
        r = upload(c, wid, photo(area, ruler=ruler), _when(week),
                   ppc=PPC if ruler else None, source="detected-ruler" if ruler else None)
        sid = sid_of(r)
        ids.append(sid)
        with app.app_context():
            s = db.session.get(Scan, sid)
            # processed automatically: outline found, quality checked, tracking state stored
            assert s.wound_id == wid and s.area_cm2 and s.method and not s.method.startswith("needs-review")
            assert s.detail is not None and s.detail.quality is not None
            assert s.assessment is not None and s.assessment.state in ("detected", "healing")
            assert bool(s.calibrated) == ruler
            if week > 1:  # compared with the previous photo of the same wound, which it could match
                reg = s.assessment.registration
                assert reg and reg["previous_scan_id"] == ids[-2] and reg["ok"]
            # one wound only, all photos on it, earlier photos untouched
            assert Wound.query.count() == 1
            assert [x.id for x in s.wound.scans] == ids
            for old_id, vals in stored.items():
                o = db.session.get(Scan, old_id)
                assert (o.area_cm2, o.calibrated, o.taken_at) == vals
            stored[sid] = (s.area_cm2, s.calibrated, s.taken_at)

        # Healing Progress refreshes from the records: no button, nothing typed in
        data, page = chart(c, wid)
        measured = [i for i, (_, ruler_) in zip(ids, WEEKS) if ruler_]
        assert [p["id"] for p in data["points"]] == measured          # valid (ruler) measurements only
        assert {g["id"] for g in data["gaps"]} == set(ids) - set(measured)  # the rest are gaps, never values
        assert all(p["area"] > 0 for p in data["points"])
        visual = page.split('id="visual"')[1].split("</section>")[0]
        assert visual.count('class="vp-item') == week                 # every photo, uncalibrated ones too
        assert f"Photo {week}</b>" in visual
        if week > 1:
            assert "vs photo" in visual or "Compared with photo" in visual
        # the result page shows no "is this the same wound?" question for a matched photo
        res = c.get(f"/my/scans/{sid}").get_data(as_text=True)
        assert "woundCheck" not in res

    # the measured trend goes the right way (synthetic wound shrinks) and the graph uses capture dates
    data, _ = chart(c, wid)
    areas = [p["area"] for p in data["points"]]
    assert areas == sorted(areas, reverse=True)

    # a new report has the latest scan, the full history and the photo-to-photo changes
    snap = _report(c, app, wid)
    assert [p["scan_id"] for p in snap["photos"]] == ids and snap["photos"][-1]["latest"]
    assert [m["scan_id"] for m in snap["measurements"]] == measured
    assert len(snap["visual_changes"]) == 4 and [v["to"] for v in snap["visual_changes"]] == [2, 3, 4, 5]
    # size is only compared between two ruler photos; the others say it is unavailable
    assert not any("Measured area" in ch for v in snap["visual_changes"][:2] for ch in v["changes"])


def test_only_uncalibrated_photos_still_show_visual_progress(app):
    c, wid = signup(app, "noruler@x.org")
    for week, area in enumerate((6.0, 5.0, 4.0), start=1):
        sid_of(upload(c, wid, photo(area), _when(week)))
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert 'id="hpChartData"' not in page  # no measurement graph is drawn from photos without a ruler
    assert "Physical measurement unavailable" not in page and "Physical wound measurement" not in page
    trend = page.split('id="visualTrend"')[1].split("</section>")[0]
    assert trend.count('class="vt-line') == 4 and trend.count("Photo ") >= 3  # drawn without any ruler
    visual = page.split('id="visual"')[1].split("</section>")[0]
    assert visual.count('class="vp-item') == 3 and "cm²" not in visual


def test_unmatched_photo_asks_which_wound_and_yes_keeps_it(app):
    c, wid = signup(app, "ask@x.org")
    sid_of(upload(c, wid, photo(6.0, seed=3), _when(1)))
    other = sid_of(upload(c, wid, photo(5.0, seed=11), _when(2)))  # different skin: can't be matched
    with app.app_context():
        reg = db.session.get(Scan, other).assessment.registration
        assert reg and not reg["ok"]
    page = c.get(f"/my/scans/{other}").get_data(as_text=True)
    assert 'id="woundCheck"' in page and "Is this your left wrist wound?" in page
    tl = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert "Is this the same wound? Tell us" in tl
    r = c.post(f"/my/scans/{other}/wound-check", data=dict(action="same"))
    assert r.status_code == 302
    with app.app_context():
        s = db.session.get(Scan, other)
        assert s.wound_check == "confirmed" and s.wound_id == wid
    assert 'id="woundCheck"' not in c.get(f"/my/scans/{other}").get_data(as_text=True)
    assert "Is this the same wound? Tell us" not in c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)


def test_photo_can_be_moved_to_the_right_wound(app):
    c, heel = signup(app, "move@x.org", location="Right heel")
    ankle = add_wound(c, "Left ankle")
    first = sid_of(upload(c, heel, photo(6.0, seed=3), _when(1)))
    wrong = sid_of(upload(c, heel, photo(5.0, seed=11), _when(2)))
    r = c.post(f"/my/scans/{wrong}/wound-check", data=dict(action="move", target=str(ankle)))
    assert r.status_code == 302
    with app.app_context():
        s = db.session.get(Scan, wrong)
        assert s.wound_id == ankle and s.wound_check == "confirmed"
        assert [x.id for x in db.session.get(Wound, heel).scans] == [first]
        assert [x.id for x in db.session.get(Wound, ankle).scans] == [wrong]
        assert s.assessment.registration is None  # first photo of the ankle: nothing earlier to compare
    # to a brand-new wound
    third = sid_of(upload(c, heel, photo(4.0, seed=12), _when(3)))
    r = c.post(f"/my/scans/{third}/wound-check", data=dict(action="move", target="new", location="Left knee"))
    assert r.status_code == 302
    with app.app_context():
        knee = Wound.query.filter_by(location="Left knee").one()
        assert db.session.get(Scan, third).wound_id == knee.id


def test_wound_check_is_private_to_the_patient(app):
    c, wid = signup(app, "own2@x.org")
    sid = sid_of(upload(c, wid, photo(6.0), _when(1)))
    c2, wid2 = signup(app, "intruder@x.org")
    # someone else's photo, and someone else's wound as a target, are both "not found"
    assert c2.post(f"/my/scans/{sid}/wound-check", data=dict(action="same")).status_code == 404
    own = sid_of(upload(c2, wid2, photo(5.0), _when(1)))
    assert c2.post(f"/my/scans/{own}/wound-check", data=dict(action="move", target=str(wid))).status_code == 404
    with app.app_context():
        assert db.session.get(Scan, sid).wound_check is None and db.session.get(Scan, own).wound_id == wid2


def test_older_photo_added_later_rechecks_the_photo_after_it(app):
    c, wid = signup(app, "late@x.org")
    w1 = sid_of(upload(c, wid, photo(6.0), _when(1)))
    w3 = sid_of(upload(c, wid, photo(4.8), _when(3)))
    with app.app_context():
        assert db.session.get(Scan, w3).assessment.registration["previous_scan_id"] == w1
    w2 = sid_of(upload(c, wid, photo(5.4), _when(2)))  # week 2 photo uploaded last
    with app.app_context():
        assert db.session.get(Scan, w3).assessment.registration["previous_scan_id"] == w2
        assert [s.id for s in db.session.get(Wound, wid).scans] == [w1, w2, w3]
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    visual = page.split('id="visual"')[1].split("</section>")[0]
    assert [int(n) for n in re.findall(r"<b>Photo (\d+)</b>", visual)] == [1, 2, 3]


def _trend(c, wid):
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    return page, page.split('id="visualTrend"')[1].split("</section>")[0]


def test_visual_trend_updates_after_each_upload_without_a_ruler(app):
    c, wid = signup(app, "trend@x.org", location="Right hand")
    ids = []
    for week, area in enumerate((6.0, 5.0, 4.0), start=1):
        ids.append(sid_of(upload(c, wid, photo(area), _when(week))))   # no ruler in any photo
        page, trend = _trend(c, wid)
        n_dots = trend.count('class="vt-dot gran"')
        if week == 1:
            assert n_dots == 0 and "One analysed photo so far" in trend
        else:
            assert n_dots == week                                       # one point per analysed photo
            assert trend.count('class="vtc-pair"') == week - 1          # one comparison per pair of photos
            assert "Visual Tissue Composition" in trend and trend.count('class="vtc-card"') == 4
            assert "do not independently establish wound healing" in trend
        # physical measurement stays unavailable, and is labelled as such, without blocking the trend
        assert "Physical measurement" not in page and "cm²</small></b>" not in page
    # stored values only: each point is the photo's own saved tissue share
    with app.app_context():
        shares = [round(db.session.get(Scan, i).granulation_pct) for i in ids]
    for v in shares:
        assert f"Red (granulation-like): {v}%" in trend
    # a refresh shows the same saved results (nothing is recomputed or lost)
    assert _trend(c, wid)[1] == trend
    home = c.get(f"/my/?wound={wid}").get_data(as_text=True)
    assert "Visual progress tracked" in home and "2 compared" in home


def test_dashboard_has_no_duplicate_navigation_buttons(app):
    c, wid = signup(app, "nodup@x.org")
    sid_of(upload(c, wid, photo(6.0), _when(1)))
    html = c.get("/my/").get_data(as_text=True)
    head = html.split('class="p-head-actions"')[1].split("</header>")[0]
    assert "Healing progress</a>" not in head and "Upload photo</a>" not in head
    assert "Report</a>" in head                                         # the report button stays
    assert 'class="me-chip"' not in head and 'aria-label="Notifications"' not in head  # in the sidebar instead
    for label in ("Healing Progress</span>", "Upload Wound Photo</span>", "Medical Reports</span>", "Notifications</span>", "My Profile</span>"):
        assert label in html                                            # still in the sidebar
