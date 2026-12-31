"""AI Wound Assistant: visual photo-to-photo comparison from the same stored analyses as the Healing Progress page.

The OpenRouter call (ai._chat) is replaced by a recorder (tests/test_chat.py), so these tests check exactly which
saved records reach the model: photos of the right wound in capture-date order, the tissue-colour changes between
them, the cautious visual direction, concerns, the stored infection-risk estimate and the AI's own side-by-side
comparison. No ruler is needed and no ruler advice is sent unless the patient asks about size.
"""
import json
from types import SimpleNamespace

import pytest

from app import db
from app.chat import topics_for, visual_direction
from app.models import Scan
from tests.test_chat import env, patient, ask  # noqa: F401  (fixture + helpers)
from tests.test_chat_companion import add_wound, progress
from tests.test_healing_progress import photo, sid_of, upload


def set_tissue(app, sid, red, yellow, dark, pink, ai=None):
    with app.app_context():
        s = db.session.get(Scan, sid)
        s.granulation_pct, s.slough_pct, s.necrotic_pct, s.epithelial_pct = red, yellow, dark, pink
        if ai is not None:
            s.ai_analysis = json.dumps(ai)
        db.session.commit()


def three_photos(app, c, wid):
    """Three photos without a ruler, uploaded out of order (the 13 Dec photo last)."""
    a = sid_of(upload(c, wid, photo(6.0), "2026-12-06T09:00"))
    b = sid_of(upload(c, wid, photo(5.0, seed=4), "2026-12-15T09:00"))
    m = sid_of(upload(c, wid, photo(5.5, seed=5), "2026-12-13T09:00"))
    set_tissue(app, a, 50, 25, 15, 10)
    set_tissue(app, m, 50, 15, 15, 20)
    set_tissue(app, b, 45, 5, 10, 40)
    return a, m, b


# --------------------------------------------------------------------------- the comparison itself
def test_progress_question_gets_a_chronological_visual_comparison_without_ruler_talk(env):
    app, rec = env
    c, wid = patient(app)
    a, m, b = three_photos(app, c, wid)
    ask(c, "How is my wound now? Is there any improvement?")
    p = progress(rec)
    v = p["visual_progress"]
    assert p["evidence"] == "visual_compared" and "COMPARE the photos" in p["how_to_answer"]
    assert [x["date_taken"][:10] for x in v["analysed_photos"]] == ["2026-12-06", "2026-12-13", "2026-12-15"]
    lv = v["latest_vs_previous"]
    assert lv["previous_photo"]["date_taken"].startswith("2026-12-13") and lv["later_photo"]["date_taken"].startswith("2026-12-15")
    pink = next(x for x in lv["tissue_colour_changes"] if x["colour"] == "pink")
    assert (pink["from_pct"], pink["to_pct"], pink["change_points"], pink["visible_change"]) == (20, 40, 20, True)
    assert lv["visual_direction"]["result"] == "some_encouraging_visual_changes"       # more pink, less yellow
    lf = v["latest_vs_first"]
    assert lf["previous_photo"]["date_taken"].startswith("2026-12-06") and lf["days_between"] == 9
    assert v["tracked_over_days"] == 9 and len(v["each_step"]) == 2
    assert p["tracking_since"]["days"] == 9
    # the values are exactly what the Healing Progress page shows for these photos
    page = c.get(f"/my/timeline?wound={wid}").get_data(as_text=True)
    assert 'data-tip-val="40%" data-tip-when="Photo 3' in page
    # no ruler / calibration advice anywhere in the progress record for a progress question
    blob = json.dumps(p)
    assert "what_would_help" not in blob and "why_no_measurement" not in blob
    assert "calibration" not in blob.lower()


def test_size_question_still_explains_how_a_size_could_be_recorded(env):
    app, rec = env
    c, wid = patient(app)
    three_photos(app, c, wid)
    ask(c, "How big is my wound in cm?")
    p = progress(rec)
    assert "confirmed ruler" in p["latest_photo"]["what_would_help"] and "optional" in p["latest_photo"]["what_would_help"]
    assert "confirmed_size_cm2" not in p["latest_photo"]                                 # still never a size without a scale


def test_concerning_colour_change_is_a_concern_to_mention(env):
    app, rec = env
    c, wid = patient(app)
    a = sid_of(upload(c, wid, photo(6.0), "2026-12-06T09:00"))
    b = sid_of(upload(c, wid, photo(5.0, seed=4), "2026-12-13T09:00"))
    set_tissue(app, a, 38, 0, 0, 62)
    set_tissue(app, b, 85, 0, 0, 15)                                                     # the real-data pattern
    ask(c, "Is my wound improving?")
    p = progress(rec)
    lv = p["visual_progress"]["latest_vs_previous"]
    assert lv["visual_direction"]["result"] == "some_changes_worth_showing_the_care_team"
    items = [x["item"] for x in p["concerns_to_mention"]]
    assert any("pink 62% → 15%" in i for i in items)
    assert not any("red 38%" in i for i in items)                                        # red alone is never judged


@pytest.mark.parametrize("before,after,expected", [
    ((50, 20, 10, 20), (50, 20, 10, 35), "some_encouraging_visual_changes"),             # more pink
    ((50, 30, 10, 10), (50, 15, 25, 10), "mixed_visual_changes"),                        # less yellow, more dark
    ((50, 10, 10, 30), (52, 12, 8, 28), "little_visible_change"),                        # all under 10 points
    ((40, 10, 10, 40), (60, 10, 10, 35), "only_red_tissue_changed"),
    ((60, 10, 10, 20), (55, 10, 25, 10), "some_changes_worth_showing_the_care_team"),
])
def test_visual_direction_rules(before, after, expected):
    mk = lambda v: SimpleNamespace(granulation_pct=v[0], slough_pct=v[1], necrotic_pct=v[2], epithelial_pct=v[3])
    assert visual_direction(mk(before), mk(after)) == expected


# --------------------------------------------------------------------------- AI review data
def test_infection_risk_and_ai_side_by_side_comparison_are_passed_as_stored(env):
    app, rec = env
    c, wid = patient(app)
    a = sid_of(upload(c, wid, photo(6.0), "2026-12-06T09:00"))
    b = sid_of(upload(c, wid, photo(5.0, seed=4), "2026-12-13T09:00"))
    set_tissue(app, a, 50, 20, 10, 20)
    set_tissue(app, b, 50, 20, 10, 25, ai={
        "infection_risk": "moderate", "periwound_skin": "mild redness at the lower edge", "wound_bed": "red, some crust",
        "comparison_with_previous": {"previous_scan_id": a, "visible_changes": ["crust at the top edge is smaller"],
                                     "patient_summary": "A little less crust than last week."}})
    ask(c, "Compare my previous and latest photos")
    p = progress(rec)
    risk = p["latest_ai_infection_risk"]
    assert risk["rating"] == "moderate" and risk["clinician_confirmed"] is False and "not a diagnosis" in risk["source"]
    assert any("infection risk as moderate" in x["item"] for x in p["concerns_to_mention"])
    lv = p["visual_progress"]["latest_vs_previous"]
    assert lv["ai_photo_comparison"]["visible_changes"] == ["crust at the top edge is smaller"]
    assert "not confirmed by a clinician" in lv["ai_photo_comparison"]["source"]
    assert p["visual_progress"]["ai_appearance_by_photo"][-1]["periwound_skin"] == "mild redness at the lower edge"
    # an AI comparison made against a different (deleted / other) photo is not used
    set_tissue(app, b, 50, 20, 10, 25, ai={"comparison_with_previous": {"previous_scan_id": 999, "visible_changes": ["x"]}})
    ask(c, "Compare my previous and latest photos")
    assert "ai_photo_comparison" not in progress(rec)["visual_progress"]["latest_vs_previous"]
    assert progress(rec)["latest_ai_infection_risk"] == "no AI infection-risk estimate recorded"


def test_photo_without_a_found_wound_is_not_compared_or_counted_as_healed(env):
    app, rec = env
    c, wid = patient(app)
    a = sid_of(upload(c, wid, photo(6.0), "2026-12-06T09:00"))
    set_tissue(app, a, 50, 20, 10, 20)
    import numpy as np
    blank = np.full((900, 1200, 3), 200, np.uint8)                                       # no wound in the photo
    upload(c, wid, blank, "2026-12-13T09:00")
    ask(c, "Is my wound healed?")
    p = progress(rec)
    v = p["visual_progress"]
    assert len(v["analysed_photos"]) == 1 and v["photos_not_compared"] != "none"
    assert "not counted as healed" in v["photos_not_compared"][0]["reason"] or "closure" in v["photos_not_compared"][0]["reason"].lower()
    assert p["evidence"] == "visual_not_comparable" and "latest_vs_previous" not in v


# --------------------------------------------------------------------------- right wound, right patient
def test_photos_of_different_wounds_and_patients_are_never_mixed(env):
    app, rec = env
    c, w1 = patient(app)
    a1 = sid_of(upload(c, w1, photo(6.0), "2026-12-06T09:00"))
    a2 = sid_of(upload(c, w1, photo(5.0, seed=4), "2026-12-13T09:00"))
    w2 = add_wound(c, "Right knee")
    b1 = sid_of(upload(c, w2, photo(4.0, seed=6), "2026-12-10T09:00"))
    set_tissue(app, a1, 50, 20, 10, 20); set_tissue(app, a2, 50, 20, 10, 30); set_tissue(app, b1, 11, 22, 33, 34)
    other, ow = patient(app, name="Other Person", email="other@x.org")
    o1 = sid_of(upload(other, ow, photo(6.0), "2026-12-07T09:00"))
    set_tissue(app, o1, 77, 7, 7, 9)
    ask(c, "How is my left heel wound now?")
    wounds = rec.context["wounds"]
    assert len(wounds) == 2
    v1 = wounds[0]["healing_progress"]["visual_progress"]
    v2 = wounds[1]["healing_progress"]["visual_progress"]
    assert [x["date_taken"][:10] for x in v1["analysed_photos"]] == ["2026-12-06", "2026-12-13"]
    assert [x["date_taken"][:10] for x in v2["analysed_photos"]] == ["2026-12-10"]
    assert "wound_in_question" in rec.context and "Left heel" in rec.context["wound_in_question"] or "named" in rec.context["wound_in_question"]
    assert '"red": 77' not in rec.system                                                 # the other patient's photo


# --------------------------------------------------------------------------- understanding the question
@pytest.mark.parametrize("q", [
    "How is my wound now?", "Is there any improvement?", "Is it getting worse?", "Has my wound healed?",
    "How long have I been tracking this wound?", "What changes have occurred since my first photograph?",
    "What is different between my previous and latest photos?", "Which photograph shows better visible progress?",
    "Why does my wound look different in these photographs?", "is my wond improvment", "any beter?",
    "What about the previous week?", "Why is my wound changing colour?",
])
def test_progress_questions_and_follow_ups_reach_the_progress_record(q):
    assert "progress" in topics_for(q), q


@pytest.mark.parametrize("q,topic", [
    ("Do I have any upcoming reminders?", "reminder"), ("When is my next wound check-in?", "reminder"),
    ("What did I record in my last journal entry?", "symptoms"),
    ("Have I recorded any collagen-alginate scaffold treatment cycles?", "dressing"),
    ("What does my latest wound report say?", "report"),
    ("What treatment am I currently tracking?", "treatment"),
])
def test_other_modules_are_reached(q, topic):
    assert topic in topics_for(q), (q, topics_for(q))


def test_follow_up_keeps_the_progress_context(env):
    app, rec = env
    c, wid = patient(app)
    three_photos(app, c, wid)
    r = ask(c, "Is my wound improving?")
    conv = r.get_json()["conversation"]["id"]
    ask(c, "What should I do now?", conv=conv)
    p = progress(rec)
    assert "visual_progress" in p and p["visual_progress"]["latest_vs_previous"]
    msgs = rec.calls[-1]
    assert any(m["role"] == "user" and "improving" in m["content"] for m in msgs[1:])  # earlier turn is in the history


def test_prompt_rules_compare_dont_nag_and_keep_safety():
    from app.ai import PATIENT_CHAT_SYSTEM as P
    assert "KEEP IT SHORT AND WARM" in P and "2 to 4 short, simple sentences" in P and "No percentages" in P
    assert "unless the patient asks for details" in P and "Never bring up rulers, stickers or calibration unless" in P
    assert "latest_ai_infection_risk" in P and "never call the wound infected" in P
    assert "Never hide a concern to sound positive" in P
    assert "never ask the patient to choose or upload earlier photos" in P
    assert "Follow-ups" in P and "spelling mistakes" in P


def test_photo_based_healing_wording_is_allowed_only_when_the_photos_are_encouraging():
    from app.chat import overclaims
    enc = {"wounds": [{"healing_progress": {"evidence": "visual_compared",
                                            "visual_progress": {"visual_direction": "some_encouraging_visual_changes"}}}]}
    mix = {"wounds": [{"healing_progress": {"evidence": "visual_compared",
                                            "visual_progress": {"visual_direction": "mixed_visual_changes"}}}]}
    t = "Good news! Comparing your photos from 3 December to 14 December, your wound looks like it is healing well."
    assert overclaims(t, enc) == []                              # the friendly short answer the patient wants
    assert overclaims(t, mix)                                    # not when the photos are mixed
    assert overclaims("Your wound is healing.", enc)             # a bare medical claim is still caught
    assert overclaims("From your photos your wound is getting worse.", enc)
    assert overclaims("From your photos, it looks healed.", enc)
