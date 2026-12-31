"""My Profile page: real data, single-action empty state, add-wound flow, profile save."""
import os
import tempfile

import pytest

from app import create_app
from app.models import Patient


@pytest.fixture
def ctx():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    c = app.test_client()
    c.post("/register", data=dict(name="Nila Roy", email="nila@x.io", password="password1"))
    return app, c


def test_empty_state_has_one_action_and_adds_a_wound(ctx):
    app, c = ctx
    page = c.get("/my/profile").get_data(as_text=True)
    assert "No Wounds Registered Yet" in page and page.count("Add Your First Wound") == 1
    assert "Set up your wound" not in page and "No wounds yet" not in page          # the duplicate action is gone
    assert page.count('name="action" value="wound"') == 1                            # one add-wound form, inside the empty state
    assert "Nila Roy" in page and "nila@x.io" in page and "Wounds tracked" in page
    r = c.post("/my/profile", data=dict(action="wound", location="Left ankle", etiology=""))
    assert r.status_code == 302 and "/my/upload" in r.headers["Location"]            # existing flow: on to the first photo
    page = c.get("/my/profile").get_data(as_text=True)
    assert "Left ankle wound" in page and "No Wounds Registered Yet" not in page and "Add Your First Wound" not in page
    assert page.count('name="action" value="wound"') == 1                            # regular "Add wound" form remains


def test_profile_save_keeps_working(ctx):
    app, c = ctx
    c.get("/my/profile")
    r = c.post("/my/profile", data=dict(action="profile", name="Nila R", dob="1980-02-03", sex="Female", diabetic="on"))
    assert r.status_code == 302
    page = c.get("/my/profile").get_data(as_text=True)
    assert 'value="Nila R"' in page and 'value="1980-02-03"' in page and "<option selected>Female</option>" in page and "checked" in page
    with app.app_context():
        p = Patient.query.filter_by(name="Nila R").one()
        assert p.diabetic and p.sex == "Female"
