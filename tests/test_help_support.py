"""Help & Support: help centre content and markup (search, categories, FAQ accordions, guides, accessibility), support
requests (validation, persistence, unique ticket IDs, attachments, history, closing), support staff updates,
ticket isolation, the AI assistant hand-off and honest language/response-time wording."""
import os
import re
import tempfile
from io import BytesIO

import cv2
import numpy as np
import pytest
from flask import url_for

from app import create_app, db
from app.help_content import CATEGORIES, FAQS, GUIDES
from app.models import Notification, SupportTicket, SupportTicketEvent, User

FETCH = {"X-Requested-With": "fetch"}
GOOD = dict(category="upload", subject="Upload stops", description="The upload stops at the Analyse step every time.")


@pytest.fixture
def app():
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      CSRF_DISABLED=True, OPENROUTER_API_KEY="", SUPPORT_STAFF_EMAILS=["staff@x.org"])


def patient(app, email, name="Pat Example", wound=True):
    c = app.test_client()
    c.post("/register", data=dict(name=name, email=email, password="password1"))
    if wound:
        c.post("/my/profile", data=dict(action="wound", location="Left heel", etiology=""))
    return c


def submit(c, **kw):
    data = dict(GOOD, **kw)
    return c.post("/my/help/tickets", data=data, headers=FETCH, content_type="multipart/form-data")


def png_bytes():
    return cv2.imencode(".png", np.full((20, 20, 3), 200, np.uint8))[1].tobytes()


# --------------------------------------------------------------------------- the help centre
def test_help_page_has_every_section_and_no_placeholder(app):
    c = patient(app, "h@x.org")
    html = c.get("/my/help").get_data(as_text=True)
    assert "Coming soon" not in html
    for s in ("How can we help you?", "Find guidance, explore WoundScan AI features and get help using your patient dashboard.",
              "Search for help, features or common questions...", "Browse help topics", "Step-by-step guides",
              "Frequently asked questions", "Recently viewed", "Ask WoundScan AI", "Contact support", "My support requests",
              "No support requests yet", "Popular questions"):
        assert s in html, s
    for cat in CATEGORIES:
        assert cat["title"].replace("&", "&amp;") in html
        for t in cat["topics"][:4]:
            assert t in html, t
    for f in FAQS:
        assert f'id="faq-{f["id"]}"' in html
    for g in GUIDES:
        assert f'<dialog class="hs-dialog" id="{g["id"]}"' in html
        assert html.count(f'data-guide="{g["id"]}"') == 1
    # the five guides the brief asked for
    for title in ("How to upload your first wound photograph", "How to add a follow-up photograph to an existing wound",
                  "How to understand your Healing Progress graph", "How to create a recurring care reminder",
                  "How to download a medical report"):
        assert title in html


def test_help_works_before_a_wound_exists_and_for_dark_comfort_mode(app):
    c = patient(app, "n@x.org", wound=False)
    assert c.get("/my/help").status_code == 200
    c.post("/my/settings/prefs", json={"theme": "dark", "comfort": True, "text_size": "xl"})
    html = c.get("/my/help").get_data(as_text=True)
    assert 'data-theme="dark"' in html and 'data-text="xl"' in html and "comfort" in html and "help.css" in html


def test_every_link_in_help_content_points_to_a_real_page(app):
    with app.test_request_context():
        for item in CATEGORIES + FAQS + GUIDES:
            go = item.get("go")
            if go:
                assert url_for(go[0]).startswith("/my"), go
    c = patient(app, "l@x.org")
    html = c.get("/my/help").get_data(as_text=True)
    for href in set(re.findall(r'class="hs-go" href="([^"#]+)', html)):
        assert c.get(href).status_code == 200, href


def test_help_content_is_accurate_and_honest():
    text = " ".join(" ".join(f["a"]) for f in FAQS).lower()
    assert "e-mail, sms or phone push" in text                       # delivery limits stated
    assert "never treated as zero" in text                           # measurement limitations
    assert "pages and this help centre are in english" in text       # no false translation claim
    assert "not a doctor, nurse or support agent" in text
    for g in GUIDES:
        assert len(g["steps"]) >= 4 and g["tips"] and g["go"]


def test_accessibility_markup(app):
    html = patient(app, "a11y@x.org").get("/my/help").get_data(as_text=True)
    assert 'role="search"' in html and '<label for="hsQ" class="sr-only">Search help</label>' in html
    n = len(FAQS)
    assert html.count('aria-expanded="false" aria-controls="faq-') == n
    assert html.count('role="region" aria-labelledby="faq-') == n
    for g in GUIDES:
        assert f'aria-labelledby="{g["id"]}-t"' in html
    for fid in ("hsCat", "hsSubject", "hsDesc"):
        assert f'<label for="{fid}">' in html and 'aria-required="true"' in html
    assert 'aria-live="polite"' in html and 'class="skip-link"' in html


def test_language_note_is_honest(app):
    html = patient(app, "lang@x.org").get("/my/help").get_data(as_text=True)
    assert "Help content is available in English." in html
    assert "தமிழ்" in html and "తెలుగు" in html and "ಕನ್ನಡ" in html  # the assistant's real languages


# --------------------------------------------------------------------------- AI assistant hand-off
def test_ask_woundscan_ai_uses_the_existing_assistant(app):
    html = patient(app, "ai@x.org").get("/my/help").get_data(as_text=True)
    assert html.count("data-ask=") >= 5 and 'id="wsChat"' in html and "generated by AI, not written by a person" in html
    assert "isn't connected right now" in html                      # no API key in tests: says so honestly
    root = os.path.dirname(os.path.dirname(__file__))
    chat_js = open(os.path.join(root, "app", "static", "js", "chatbot.js"), encoding="utf-8").read()
    assert "window.WoundScanChat = { open: openPanel, close: closeAll, ask }" in chat_js
    from app.ai import PATIENT_CHAT_SYSTEM
    assert "APP HELP" in PATIENT_CHAT_SYSTEM and "never a human support agent" in PATIENT_CHAT_SYSTEM
    assert "Help & Support > Contact support" in PATIENT_CHAT_SYSTEM


# --------------------------------------------------------------------------- support requests
def test_validation_rejects_bad_input_and_saves_nothing(app):
    c = patient(app, "v@x.org")
    j = submit(c, category="", subject="Hi", description="short").get_json()
    assert j["ok"] is False and set(j["errors"]) == {"category", "subject", "description"}
    assert submit(c, category="not-a-category").get_json()["errors"]["category"]
    assert submit(c, subject="x" * 130).status_code == 400
    assert submit(c, description="y" * 4001).status_code == 400
    r = submit(c, attachment=(BytesIO(b"MZ fake"), "virus.exe"))
    assert "JPG, PNG or PDF" in r.get_json()["errors"]["attachment"]
    r = submit(c, attachment=(BytesIO(b"not really a png"), "shot.png"))
    assert "doesn't look like" in r.get_json()["errors"]["attachment"]
    r = submit(c, attachment=(BytesIO(b"%PDF-" + b"0" * (5 * 1024 * 1024)), "big.pdf"))
    assert "larger than 5 MB" in r.get_json()["errors"]["attachment"]
    with app.app_context():
        assert SupportTicket.query.count() == 0


def test_ticket_is_saved_with_unique_id_and_listed(app):
    c = patient(app, "t@x.org")
    refs = set()
    for i in range(6):
        j = submit(c, subject=f"Problem number {i}").get_json()
        assert j["ok"] and re.fullmatch(r"WS-[A-HJ-NP-Z2-9]{6}", j["ticket"]["ref"])
        refs.add(j["ticket"]["ref"])
    assert len(refs) == 6
    with app.app_context():
        t = SupportTicket.query.filter_by(ref=j["ticket"]["ref"]).one()
        u = User.query.filter_by(email="t@x.org").one()
        assert (t.user_id, t.name, t.email, t.status, t.category_label) == (u.id, "Pat Example", "t@x.org", "submitted", "Photo upload problem")
        assert [e.kind for e in t.events] == ["submitted"]
        assert Notification.query.filter_by(user_id=u.id, event="ticket_submitted").count() == 6
    html = c.get("/my/help").get_data(as_text=True)
    for ref in refs:
        assert ref in html
    assert "Submitted" in html and "No support requests yet" in html  # empty state is in the page but hidden
    assert 'id="hsReqEmpty" hidden' in html


def test_non_javascript_submit_redirects_to_the_ticket(app):
    c = patient(app, "nojs@x.org")
    r = c.post("/my/help/tickets", data=GOOD)
    assert r.status_code == 302 and "/my/help/tickets/WS-" in r.headers["Location"]
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Upload stops" in page and "Request submitted" in page and "no reply time is promised" in page


def test_attachment_is_stored_and_only_owner_or_staff_can_download(app):
    c = patient(app, "f@x.org")
    j = submit(c, attachment=(BytesIO(png_bytes()), "screen.png")).get_json()
    ref = j["ticket"]["ref"]
    r = c.get(f"/my/help/tickets/{ref}/attachment")
    assert r.status_code == 200 and r.data.startswith(b"\x89PNG") and "attachment" in r.headers["Content-Disposition"]
    other = patient(app, "g@x.org", name="Someone Else")
    assert other.get(f"/my/help/tickets/{ref}/attachment").status_code == 404
    staff = app.test_client()
    staff.post("/register", data=dict(name="Staff", email="staff@x.org", password="password1", role="doctor"))
    assert staff.get(f"/my/help/tickets/{ref}/attachment").status_code == 200


def test_add_information_and_close(app):
    c = patient(app, "i@x.org")
    ref = submit(c).get_json()["ticket"]["ref"]
    c.post(f"/my/help/tickets/{ref}/note", data=dict(body="It happens on my phone too."))
    c.post(f"/my/help/tickets/{ref}/close")
    with app.app_context():
        t = SupportTicket.query.filter_by(ref=ref).one()
        assert t.status == "closed" and [e.kind for e in t.events] == ["submitted", "patient_note", "status"]
    r = c.post(f"/my/help/tickets/{ref}/note", data=dict(body="More"), follow_redirects=True)
    assert "This request is closed" in r.get_data(as_text=True)


def test_rate_limit(app):
    c = patient(app, "rl@x.org")
    for _ in range(10):
        assert submit(c).status_code == 200
    assert submit(c).status_code == 429


# --------------------------------------------------------------------------- staff and isolation
def test_staff_updates_status_and_patient_sees_it(app):
    c = patient(app, "s@x.org")
    ref = submit(c).get_json()["ticket"]["ref"]
    doctor = app.test_client()
    doctor.post("/register", data=dict(name="Dr Not Staff", email="doc@x.org", password="password1", role="doctor"))
    assert doctor.get("/support/tickets").status_code == 404           # only listed staff accounts
    assert doctor.post(f"/support/tickets/{ref}", data=dict(status="resolved")).status_code == 404
    staff = app.test_client()
    staff.post("/register", data=dict(name="Staff", email="staff@x.org", password="password1", role="doctor"))
    assert ref in staff.get("/support/tickets").get_data(as_text=True)
    staff.post(f"/support/tickets/{ref}", data=dict(status="waiting", message="Which browser do you use?"))
    with app.app_context():
        t = SupportTicket.query.filter_by(ref=ref).one()
        assert t.status == "waiting" and t.events[-1].author == "staff"
        n = Notification.query.filter_by(event="ticket_updated").one()
        assert n.priority == "action" and n.action_url == f"/my/help/tickets/{ref}" and "Waiting for Information" in n.title
    page = c.get(f"/my/help/tickets/{ref}").get_data(as_text=True)
    assert "Which browser do you use?" in page and "Support team changed the status to Waiting for Information" in page
    assert "Send the information support asked for" in page
    assert staff.post(f"/support/tickets/{ref}", data=dict(status="bogus")).status_code == 400


def test_ticket_isolation(app):
    a = patient(app, "one@x.org")
    ref = submit(a).get_json()["ticket"]["ref"]
    b = patient(app, "two@x.org", name="Other Person")
    for method, path in (("get", f"/my/help/tickets/{ref}"), ("get", f"/my/help/tickets/{ref}/attachment"),
                         ("post", f"/my/help/tickets/{ref}/note"), ("post", f"/my/help/tickets/{ref}/close")):
        assert getattr(b, method)(path, data=dict(body="hi")).status_code == 404, path
    assert ref not in b.get("/my/help").get_data(as_text=True)
    with app.app_context():
        assert SupportTicket.query.filter_by(ref=ref).one().status == "submitted"
        assert SupportTicketEvent.query.count() == 1
