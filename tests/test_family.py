"""Family profiles: one login, several people. Each person's wounds, photos, reports and chats stay separate."""
import re

from app import db
from app.models import ChatConversation, MedicalReport as Report, Patient, User, Wound
from tests.test_chat import ask, env, patient  # noqa: F401
from tests.test_healing_progress import photo, upload


def add_family_wound(c, name="Lakshmi", age="62", relation="Mother", location="Right foot", sex="Female"):
    return c.post("/my/profile", data=dict(action="wound", return_to="wounds", person="new", person_name=name,
                                           person_age=age, person_relation=relation, person_sex=sex,
                                           location=location, etiology=""))


def test_single_person_account_looks_exactly_as_before(env):
    app, _ = env
    c, _ = patient(app)
    page = c.get("/my/").get_data(as_text=True)
    assert "fam-switch" not in page and "Showing records of" not in page
    wounds = c.get("/my/wounds").get_data(as_text=True)
    assert "Whose wound is this?" in wounds and "A family member" in wounds


def test_adding_a_family_members_wound_makes_a_separate_person_and_shows_their_records(env):
    app, _ = env
    c, own_wid = patient(app)
    r = add_family_wound(c)
    assert r.status_code == 302 and "/my/upload" in r.headers["Location"]
    wid = int(re.search(r"wound=(\d+)", r.headers["Location"]).group(1))
    with app.app_context():
        u = User.query.filter_by(email="zelda.q@example.org").one()
        people = u.patients.order_by(Patient.id).all()
        assert len(people) == 2
        mom = people[1]
        assert (mom.name, mom.relation, mom.age, mom.sex) == ("Lakshmi", "Mother", 62, "Female")
        assert db.session.get(Wound, wid).patient_id == mom.id
        assert u.name == "Zelda Quixote"                     # the account holder is unchanged
    home = c.get("/my/").get_data(as_text=True)
    assert "Showing records of" in home and "Showing records of</small><b>Lakshmi</b>" in home
    assert "Right foot" in home and "Left heel" not in home       # only Mother's wound
    with app.app_context():
        owner_id = User.query.filter_by(email="zelda.q@example.org").one().patients.order_by(Patient.id).first().id
    c.post("/my/family/switch", data=dict(person=owner_id, next="/my/"))
    home = c.get("/my/").get_data(as_text=True)
    assert "Showing records of</small><b>Zelda Quixote</b>" in home and "Left heel" in home and "Right foot" not in home


def test_family_member_needs_name_age_and_relationship(env):
    app, _ = env
    c, _ = patient(app)
    for bad in (dict(name=""), dict(age="abc"), dict(age="150"), dict(relation="Neighbour")):
        r = add_family_wound(c, **bad)
        assert r.headers["Location"].endswith("/my/wounds")
    with app.app_context():
        assert Patient.query.count() == 1 and Wound.query.count() == 1


def test_cannot_switch_to_or_add_wounds_for_someone_on_another_account(env):
    app, _ = env
    c, _ = patient(app)
    other, _ = patient(app, name="Other Person", email="other@example.org")
    add_family_wound(other, name="Raju", relation="Son", age="9")
    with app.app_context():
        raju = Patient.query.filter_by(name="Raju").one()
        rid, rwid = raju.id, raju.wounds[0].id
    assert c.post("/my/family/switch", data=dict(person=rid)).status_code == 404
    assert c.post("/my/profile", data=dict(action="wound", person=str(rid), location="Arm")).status_code == 404
    assert "Raju" not in c.get(f"/my/wounds?wound={rwid}").get_data(as_text=True)


def test_link_to_a_family_members_wound_shows_that_person(env):
    app, _ = env
    c, own_wid = patient(app)
    wid = int(re.search(r"wound=(\d+)", add_family_wound(c).headers["Location"]).group(1))
    with app.app_context():
        owner_id = Patient.query.filter_by(relation=None).first().id
    c.post("/my/family/switch", data=dict(person=owner_id))
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert "Showing records of</small><b>Lakshmi</b>" in page and "Right foot" in page


def test_chats_and_reports_stay_with_each_person(env):
    app, rec = env
    c, own_wid = patient(app)
    upload(c, own_wid, photo(5.0), "2026-11-01T09:00")
    ask(c, "How is my wound?")
    wid = int(re.search(r"wound=(\d+)", add_family_wound(c).headers["Location"]).group(1))
    upload(c, wid, photo(4.0), "2026-11-02T09:00")
    assert c.get("/my/chat/api/conversations").get_json()["conversations"] == []   # Mother has no chats yet
    d = ask(c, "How is her wound?").get_json()
    assert d["conversation"]["id"]
    assert "Right foot" in rec.system and "Left heel" not in rec.system   # the assistant only sees Mother's records
    with app.app_context():
        mom = Patient.query.filter_by(name="Lakshmi").one()
        assert ChatConversation.query.filter_by(patient_id=mom.id).count() == 1
    c.post("/my/reports/generate", data=dict(wound_id=wid))
    with app.app_context():
        r = Report.query.filter_by(wound_id=wid).one()
        snap = r.snapshot if isinstance(r.snapshot, dict) else __import__("json").loads(r.snapshot)
        assert snap["patient"]["name"] == "Lakshmi" and snap["patient"]["age"] == 62
    with app.app_context():
        owner_id = Patient.query.filter_by(relation=None).first().id
    c.post("/my/family/switch", data=dict(person=owner_id))
    convs = c.get("/my/chat/api/conversations").get_json()["conversations"]
    assert len(convs) == 1 and convs[0]["id"] != d["conversation"]["id"]


def test_editing_a_family_member_does_not_rename_the_account(env):
    app, _ = env
    c, _ = patient(app)
    add_family_wound(c)
    c.post("/my/profile", data=dict(action="profile", name="Lakshmi Devi", relation="Mother", age="63", sex="Female"))
    with app.app_context():
        u = User.query.filter_by(email="zelda.q@example.org").one()
        mom = Patient.query.filter_by(relation="Mother").one()
        assert u.name == "Zelda Quixote" and mom.name == "Lakshmi Devi" and mom.age == 63


def test_my_wounds_always_lists_every_family_members_saved_wounds(env):
    app, _ = env
    c, own_wid = patient(app)
    add_family_wound(c, name="Dhivya", relation="Sister", age="19", location="Right arm")
    add_family_wound(c, name="Preethi", relation="Sister", age="21", location="Right hand")
    page = c.get("/my/wounds").get_data(as_text=True)       # now showing Preethi
    assert "Right hand wound" in page
    assert "Other family members&#39; wounds" in page or "Other family members' wounds" in page
    assert "Dhivya" in page and "Right arm wound" in page and "Left heel wound" in page   # nothing is hidden or lost
    assert 'class="fam-bar"' not in page and "fam-switch" in page   # one switcher, in the sidebar
    with app.app_context():
        arm = Wound.query.filter_by(label="Right arm wound").one().id
    detail = c.get(f"/my/wounds/{arm}").get_data(as_text=True)    # opening Dhivya's wound shows Dhivya
    assert "Right arm" in detail and re.search(r'Showing records of</small><b>Dhivya', detail)
    with app.app_context():
        preethi = Patient.query.filter_by(name="Preethi").one().id
    r = c.post("/my/family/switch", data=dict(person=preethi, next=f"/my/wounds/{arm}"))
    assert r.headers["Location"].endswith("/my/wounds")          # not back to Dhivya's wound page


def test_deleting_a_family_member_removes_only_their_records(env):
    import os
    from app.models import JournalEntry, Scan
    app, _ = env
    c, own_wid = patient(app)
    wid = int(re.search(r"wound=(\d+)", add_family_wound(c).headers["Location"]).group(1))
    assert upload(c, wid, photo(900), "2026-12-01T10:00").status_code == 302
    c.post("/my/chat/api/conversations", json={})
    with app.app_context():
        mom = Patient.query.filter_by(name="Lakshmi").one()
        mid = mom.id
        files = [os.path.join(app.config["UPLOAD_FOLDER"], s.image_path) for s in Scan.query.filter_by(wound_id=wid)]
        assert files and all(os.path.exists(f) for f in files)
        owner_id = Patient.query.filter_by(relation=None).one().id
    page = c.get("/my/").get_data(as_text=True)
    assert f'id="famdel-{mid}"' in page and "Delete Lakshmi and all their records?" in page
    assert f'id="famdel-{owner_id}"' not in page           # no bin for the account holder
    r = c.post(f"/my/family/{mid}/delete")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Patient, mid) is None and db.session.get(Wound, wid) is None
        assert Scan.query.filter_by(wound_id=wid).count() == 0
        assert ChatConversation.query.filter_by(patient_id=mid).count() == 0
        assert JournalEntry.query.filter_by(patient_id=mid).count() == 0
        assert db.session.get(Wound, own_wid) is not None      # the account holder's wound is untouched
    assert not any(os.path.exists(f) for f in files)
    assert "Lakshmi and all their records were deleted." in c.get("/my/").get_data(as_text=True)
    home = c.get("/my/").get_data(as_text=True)
    assert "Lakshmi" not in home and "fam-switch" not in home and "Left heel" in home


def test_cannot_delete_the_account_holder_or_another_accounts_family_member(env):
    app, _ = env
    c, own_wid = patient(app)
    add_family_wound(c)
    other, _ = patient(app, name="Other Person", email="other@example.org")
    add_family_wound(other, name="Raju", relation="Son", age="9")
    with app.app_context():
        owner_id = Patient.query.filter_by(name="Zelda Quixote").one().id
        raju = Patient.query.filter_by(name="Raju").one().id
    c.post(f"/my/family/{owner_id}/delete")
    assert c.post(f"/my/family/{raju}/delete").status_code == 404
    with app.app_context():
        assert db.session.get(Patient, owner_id) is not None and db.session.get(Patient, raju) is not None
        assert db.session.get(Wound, own_wid) is not None


def test_other_family_member_can_type_their_own_relationship(env):
    app, _ = env
    c, _ = patient(app)
    page = c.get("/my/wounds").get_data(as_text=True)
    assert 'name="person_relation_other"' in page and "data-rel-other" in page
    # "Other family member" with nothing typed, or with numbers, is refused
    for typed in ("", "  ", "12345", "<b>x</b>", "x" * 31):
        r = c.post("/my/profile", data=dict(action="wound", return_to="wounds", person="new", person_name="Anu",
                                            person_age="30", person_relation="Other family member",
                                            person_relation_other=typed, location="Arm"))
        assert r.headers["Location"].endswith("/my/wounds"), typed
    with app.app_context():
        assert Patient.query.filter_by(name="Anu").count() == 0
    r = c.post("/my/profile", data=dict(action="wound", return_to="wounds", person="new", person_name="Anu",
                                        person_age="30", person_relation="Other family member",
                                        person_relation_other="  cousin  sister ", location="Arm"))
    assert "/my/upload" in r.headers["Location"]
    with app.app_context():
        anu = Patient.query.filter_by(name="Anu").one()
        assert anu.relation == "Cousin sister"
    home = c.get("/my/").get_data(as_text=True)
    assert "Showing records of</small><b>Anu</b>" in home
    prof = c.get("/my/profile").get_data(as_text=True)
    assert 'value="Cousin sister"' in prof and "<option selected>Other family member</option>" in prof
    # editing it on the profile page
    c.post("/my/profile", data=dict(action="profile", name="Anu", relation="Other family member",
                                    relation_other="Niece", age="30"))
    with app.app_context():
        assert Patient.query.filter_by(name="Anu").one().relation == "Niece"
    c.post("/my/profile", data=dict(action="profile", name="Anu", relation="Sister", relation_other="ignored", age="30"))
    with app.app_context():
        assert Patient.query.filter_by(name="Anu").one().relation == "Sister"


def _layout(html):
    """The page's structure inside <main>: every element and its classes, without the text."""
    main = html[html.index("<main"):html.index("</main>")]
    return re.findall(r'<([a-z0-9]+)(?:[^>]*?class="([^"]*)")?', main)


def test_family_members_dashboard_looks_exactly_like_the_account_holders(env):
    app, _ = env
    c, own_wid = patient(app)
    c.get(f"/my/?wound={own_wid}")
    mine = c.get(f"/my/?wound={own_wid}").get_data(as_text=True)
    add_family_wound(c, location="Left hand")
    c.get("/my/")
    theirs = c.get("/my/").get_data(as_text=True)
    assert "Left hand" in theirs and "Showing Lakshmi" not in theirs
    assert _layout(mine) == _layout(theirs)


def test_with_a_photo_the_family_members_dashboard_still_matches(env):
    app, _ = env
    c, own_wid = patient(app)
    assert upload(c, own_wid, photo(900), "2026-12-01T10:00").status_code == 302
    c.get(f"/my/?wound={own_wid}")
    mine = c.get(f"/my/?wound={own_wid}").get_data(as_text=True)
    wid = int(re.search(r"wound=(\d+)", add_family_wound(c).headers["Location"]).group(1))
    assert upload(c, wid, photo(900), "2026-12-01T10:00").status_code == 302
    c.get("/my/")
    theirs = c.get("/my/").get_data(as_text=True)
    assert "Latest check-in" in mine and "Latest check-in" in theirs
    assert _layout(mine) == _layout(theirs)
