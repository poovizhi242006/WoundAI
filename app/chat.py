"""Patient chat assistant: conversations, language handling and the patient-record context given to the AI.

Every request is tied to the signed-in user. Conversations are looked up by (id, user_id), so one patient can
never open, rename or delete another patient's chat. The record context is read fresh from the database for
each question (so new photos, analyses and reports are included as soon as they are saved), holds only this
patient's data, leaves out name and MRN, and gives a size only for photos with a physical measurement.
"""
import json
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import or_

from . import ai, db
from .models import (CHAT_LANGUAGES, SYMPTOMS, CareReminder, JournalEntry, ChatConversation, ChatMessage, ChatPreference, MedicalReport, Patient,
                     Treatment)
from .family import active_patient
from .reports import photo_status, rule_based_summary, wound_code
from .tracking import TISSUE_CHANGE_PTS, assessment_for, visual_progress

bp = Blueprint("chat", __name__, url_prefix="/my/chat/api")

LANG_CODES = ("auto", *CHAT_LANGUAGES)
PENDING_TIMEOUT = timedelta(seconds=180)
HISTORY_TURNS = 12
PAGE = 60

# --------------------------------------------------------------------------- language

_SCRIPTS = {"ta": (0x0B80, 0x0BFF), "te": (0x0C00, 0x0C7F), "kn": (0x0C80, 0x0CFF), "hi": (0x0900, 0x097F)}


def detect_language(text):
    """'ta' / 'te' / 'kn' / 'hi' (Devanagari) when the text is mostly in that script, 'en' for Latin letters, None if neither.
    Romanised Tamil/Telugu/Kannada reads as 'en' here; the AI is told to recognise it."""
    counts = {k: 0 for k in _SCRIPTS}
    latin = 0
    for ch in text or "":
        o = ord(ch)
        if ("a" <= ch.lower() <= "z"):
            latin += 1
            continue
        for k, (lo, hi) in _SCRIPTS.items():
            if lo <= o <= hi:
                counts[k] += 1
                break
    best = max(counts, key=counts.get)
    if counts[best] >= 2 and counts[best] >= latin * 0.3:
        return best
    return "en" if latin else None


_ALLOWED_LATIN = re.compile(r"WoundScan(\s*AI)?|\bW-\d+|\bWSR-[\d-]+|\bAI\b|\bcm²?|\bmm\b|\bPDF\b|\bOK\b", re.I)
_FOREIGN = [(0x0600, 0x06FF), (0x0980, 0x0AFF), (0x0D00, 0x0D7F)]  # Arabic, Bengali-Gujarati-Oriya, Malayalam


def mixed_script(text, lang):
    """True when an answer meant for ``lang`` carries characters of another Indic (or Arabic) script."""
    others = [rng for k, rng in _SCRIPTS.items() if k != lang] + _FOREIGN
    n = sum(1 for ch in text or "" if any(lo <= ord(ch) <= hi for lo, hi in others))
    if n >= 2:
        return True
    if lang in _SCRIPTS:  # English words left inside a Tamil/Telugu/Kannada answer (codes, units and "AI" are fine)
        rest = _ALLOWED_LATIN.sub(" ", text or "")
        return len(re.findall(r"[A-Za-z]{3,}", rest)) >= 4
    return False


def target_language(question, preference):
    """Which language the answer should be in: the script the patient wrote in, else their chosen language."""
    found = detect_language(question)
    if found in _SCRIPTS:
        return found
    return preference if preference in CHAT_LANGUAGES else "auto"


# --------------------------------------------------------------------------- topics (what to retrieve)

TOPICS = {
    "report": ["report", "summary of my", "document", "அறிக்கை", "ரிப்போர்ட்", "నివేదిక", "రిపోర్ట్", "ವರದಿ", "ರಿಪೋರ್ಟ್", "रिपोर्ट", "प्रतिवेदन"],
    "dressing": ["dressing", "bandage", "scaffold", "கட்டு", "டிரஸ்ஸிங்", "బ్యాండేజ్", "కట్టు", "డ్రెస్సింగ్",
                 "ಡ್ರೆಸ್ಸಿಂಗ್", "ಬ್ಯಾಂಡೇಜ್", "ಪಟ್ಟಿ", "पट्टी", "ड्रेसिंग", "बैंडेज"],
    "treatment": ["treat", "therapy", "applied", "recommend", "advice", "advised", "doctor said", "nurse said",
                  "care plan", "instruction", "schedule", "சிகிச்சை", "చికిత్స", "ಚಿಕಿತ್ಸೆ", "इलाज", "उपचार"],
    "medication": ["medic", "medicine", "tablet", "drug", "prescri", "antibiotic", "pill", "dose", "dosage", "demo",
                   "sample", "மருந்துச்சீட்டு", "ప్రిస్క్రిప్షన్", "ಪ್ರಿಸ್ಕ್ರಿಪ್ಷನ್", "ಔಷಧಿ ಚೀಟಿ",
                   "capsule", "ointment", "cream", "syrup", "injection", "recommend", "மருந்து", "மாத்திரை",
                   "మందు", "మాత్ర", "ಔಷಧ", "ಮಾತ್ರೆ", "दवा", "दवाई", "गोली", "पर्चा", "प्रिस्क्रिप्शन", "खुराक"],
    "photo": ["photo", "picture", "image", "pic", "scan", "upload", "புகைப்பட", "படம்", "ఫోటో", "చిత్రం", "ಫೋಟೋ", "ಚಿತ್ರ", "फोटो", "तस्वीर", "चित्र"],
    "measurement": ["measure", "size", "area", "cm", "big", "small", "length", "width", "அளவு", "பரப்பு", "కొలత",
                    "పరిమాణం", "విస్తీర్ణం", "ಅಳತೆ", "ಗಾತ್ರ", "ವಿಸ್ತೀರ್ಣ", "माप", "आकार", "साइज़", "क्षेत्रफल"],
    "progress": ["progress", "heal", "change", "compare", "improv", "better", "worse", "trend", "graph", "first",
                 "initial", "previous", "smaller", "bigger", "larger", "shrink", "fast", "quick", "slow", "closed",
                 "condition", "how is my wound", "how's my wound", "latest photo", "last photo", "two photos",
                 "recover", "getting on", "how is it", "how does it look", "look like", "looks", "appearance",
                 "differen", "colour", "color", "crust", "scab", "skin", "since", "last week", "previous week",
                 "history", "how long", "tracking", "infect", "now?", "wound now", "any improvement", "wond", "heal",
                 "imporv", "improvment", "beter", "wors", "குணம", "முன்னேற்ற", "ஒப்பி", "நிலை", "சிறிய", "మాన", "నయం", "పురోగతి",
                 "పోల్చ", "పరిస్థితి", "చిన్న", "ವಾಸಿ", "ಪ್ರಗತಿ", "ಹೋಲಿಸ", "ಸ್ಥಿತಿ", "ಚಿಕ್ಕ", "ठीक", "भर रहा", "सुधार", "प्रगति", "तुलना", "हालत", "स्थिति", "बेहतर", "खराब", "घाव कैसा", "theek", "sudhar"],
    "symptoms": ["pain", "red", "swell", "discharge", "pus", "fever", "smell", "odour", "odor", "journal", "symptom",
                 "itch", "bleed", "வலி", "வீக்க", "சிவப்", "சீழ்", "காய்ச்சல்", "నొప్పి", "వాపు", "ఎరుపు", "చీము",
                 "జ్వరం", "ನೋವು", "ಊತ", "ಕೆಂಪು", "ಕೀವು", "ಜ್ವರ", "दर्द", "सूजन", "लाली", "लाल", "मवाद", "बुखार", "बदबू", "खुजली", "खून"],
    "profile": ["allerg", "medical history", "health condition", "conditions", "diabet", "profile", "my age", "ஒவ்வாமை", "நீரிழிவு", "అలెర్జీ",
                "మధుమేహ", "ಅಲರ್ಜಿ", "ಮಧುಮೇಹ", "एलर्जी", "मधुमेह", "डायबिटीज", "शुगर"],
    "reminder": ["remind", "schedule", "appointment", "upcoming", "due", "today", "tomorrow", "calendar", "next visit",
                 "follow-up", "follow up", "snooze", "check-in", "check in", "next check", "missed", "நினைவூட்ட", "அட்டவணை", "சந்திப்பு", "రిమైండర్", "షెడ్యూల్",
                 "అపాయింట్", "ಜ್ಞಾಪನ", "ವೇಳಾಪಟ್ಟಿ", "ಅಪಾಯಿಂಟ್", "रिमाइंडर", "याद", "अपॉइंटमेंट", "समय-सारणी"],
}
ALL_TOPICS = set(TOPICS)


def topics_for(*texts):
    found = set()
    for text in texts:
        low = (text or "").lower()
        for topic, words in TOPICS.items():
            if any(w in low for w in words):
                found.add(topic)
    return found


TITLES = {  # topic -> title per language (first match in this order wins)
    "report": {"en": "Understanding My Medical Report", "ta": "என் மருத்துவ அறிக்கை", "te": "నా వైద్య నివేదిక",
               "kn": "ನನ್ನ ವೈದ್ಯಕೀಯ ವರದಿ", "hi": "मेरी मेडिकल रिपोर्ट"},
    "dressing": {"en": "Dressing Change Information", "ta": "கட்டு மாற்றம் பற்றிய தகவல்", "te": "డ్రెస్సింగ్ మార్పు సమాచారం",
                 "kn": "ಡ್ರೆಸ್ಸಿಂಗ್ ಬದಲಾವಣೆ ಮಾಹಿತಿ", "hi": "ड्रेसिंग बदलने की जानकारी"},
    "medication": {"en": "Medication Records", "ta": "மருந்துப் பதிவுகள்", "te": "మందుల రికార్డులు", "kn": "ಔಷಧ ದಾಖಲೆಗಳು", "hi": "दवाओं का रिकॉर्ड"},
    "treatment": {"en": "Treatment History", "ta": "சிகிச்சை வரலாறு", "te": "చికిత్స చరిత్ర", "kn": "ಚಿಕಿತ್ಸೆಯ ಇತಿಹಾಸ", "hi": "इलाज का इतिहास"},
    "progress": {"en": "Wound Healing Progress", "ta": "காயம் குணமடையும் முன்னேற்றம்", "te": "గాయం మానే పురోగతి",
                 "kn": "ಗಾಯ ವಾಸಿಯಾಗುವ ಪ್ರಗತಿ", "hi": "घाव भरने की प्रगति"},
    "measurement": {"en": "Latest Wound Measurement", "ta": "சமீபத்திய காய அளவு", "te": "తాజా గాయం కొలత",
                    "kn": "ಇತ್ತೀಚಿನ ಗಾಯದ ಅಳತೆ", "hi": "घाव का ताज़ा माप"},
    "photo": {"en": "My Wound Photographs", "ta": "என் காயப் புகைப்படங்கள்", "te": "నా గాయం ఫోటోలు", "kn": "ನನ್ನ ಗಾಯದ ಫೋಟೋಗಳು", "hi": "मेरे घाव की तस्वीरें"},
    "symptoms": {"en": "Symptoms and Wound Care", "ta": "அறிகுறிகள் மற்றும் காயப் பராமரிப்பு", "te": "లక్షణాలు మరియు గాయం సంరక్షణ",
                 "kn": "ಲಕ್ಷಣಗಳು ಮತ್ತು ಗಾಯದ ಆರೈಕೆ", "hi": "लक्षण और घाव की देखभाल"},
    "reminder": {"en": "My Care Reminders", "ta": "என் பராமரிப்பு நினைவூட்டல்கள்", "te": "నా సంరక్షణ రిమైండర్లు",
                 "kn": "ನನ್ನ ಆರೈಕೆ ಜ್ಞಾಪನೆಗಳು", "hi": "मेरे देखभाल रिमाइंडर"},
    "profile": {"en": "My Health Profile", "ta": "என் சுகாதார விவரங்கள்", "te": "నా ఆరోగ్య వివరాలు", "kn": "ನನ್ನ ಆರೋಗ್ಯ ವಿವರಗಳು", "hi": "मेरी स्वास्थ्य जानकारी"},
}


def auto_title(question, language):
    found = topics_for(question)
    lang = language if language in CHAT_LANGUAGES else "en"
    for topic, names in TITLES.items():
        if topic in found:
            return names[lang]
    words = re.sub(r"\s+", " ", question).strip().rstrip("?.!")
    if len(words) > 48:
        words = words[:48].rsplit(" ", 1)[0] + "…"
    return (words[:1].upper() + words[1:]) or "New chat"


# --------------------------------------------------------------------------- patient record context


def _iso(d):
    if isinstance(d, datetime):
        return d.isoformat(timespec="minutes")
    return d.isoformat() if d else None


def _r(v, n=2):
    return round(v, n) if isinstance(v, (int, float)) else None


def _symptoms(scan):
    d = scan.detail
    if not d or not d.has_symptoms:
        return None
    out = {label.lower(): ("yes" if getattr(d, key) else "no") for key, label in SYMPTOMS if getattr(d, key) is not None}
    if d.pain_score is not None:
        out["pain_0_to_10"] = d.pain_score
    if d.other_symptoms:
        out["other"] = d.other_symptoms
    return out


def _ai_review(scan):
    a = scan.ai
    if not a:
        return "not run for this photo"
    iq = a.get("image_quality") or {}
    keep = {k: a.get(k) for k in ("patient_summary", "wound_bed", "exudate", "wound_edges", "periwound_skin",
                                  "infection_risk", "healing_stage") if a.get(k)}
    if a.get("red_flags"):
        keep["red_flags"] = a["red_flags"]
    if iq.get("issues"):
        keep["image_issues"] = iq["issues"]
    if a.get("see_doctor_now"):
        keep["advised_contacting_care_team"] = True
    keep["source"] = "AI-generated photo review, not clinician-confirmed"
    keep["reviewed_at"] = _iso(scan.ai_analyzed_at)
    return keep


def _photo(scan, no, detail=True, size_question=False):
    key, label, reason = photo_status(scan)
    out = {"photo_no": no, "captured": _iso(scan.taken_at), "uploaded": _iso(scan.created_at), "analysis_result": label,
           "in_simple_words": PLAIN_RESULT.get(key, label)}
    if scan.date_issue:
        out["capture_date_unconfirmed"] = scan.date_issue
    if scan.excluded_from_tracking:
        out["excluded_from_healing_tracking"] = True  # patient's choice: kept, but not used for progress
    if scan.has_measurement:
        out["physical_measurement"] = {"area_cm2": _r(scan.area_cm2), "length_cm": _r(scan.length_cm, 1),
                                       "width_cm": _r(scan.width_cm, 1), "scale": scan.scale_label}
    else:
        out["physical_measurement"] = None
        out["outline_found"] = scan.outlined
        if reason and (size_question or key in PLAIN_NEXT_STEP):  # no repeated "no ruler" notes unless asked about size
            out["why_no_measurement"] = reason
        if key in PLAIN_NEXT_STEP:
            out["what_would_help"] = PLAIN_NEXT_STEP[key]
        elif key == "estimated" and size_question:
            out["what_would_help"] = SIZE_NEXT_STEP
    if not detail:
        return out
    if scan.outlined:
        out["tissue_colour_estimate_pct"] = {"granulation": _r(scan.granulation_pct, 0), "slough": _r(scan.slough_pct, 0),
                                             "necrotic": _r(scan.necrotic_pct, 0), "epithelial_other": _r(scan.epithelial_pct, 0),
                                             "source": "colour-based AI estimate, not a lab test"}
        out["outline_confidence"] = _r(scan.confidence)
    q = scan.detail.quality if scan.detail else None
    if q:
        out["image_quality"] = {"overall": q.get("overall"), "title": q.get("title"),
                                "issues": [c.get("message") for c in q.get("checks", []) if c.get("status") in ("warn", "poor")]}
    a = assessment_for(scan)
    if a is not None:
        track = {"state": a.label, "analysis_source": a.source_label}
        if a.closure_label:
            track["closure"] = a.closure_label
            if a.closure_reviewer_name:
                track["closure_reviewer"] = a.closure_reviewer_name
        if a.reasons:
            track["reasons"] = [r.get("title") for r in a.reasons if r.get("title")]
        out["tracking"] = track
    sym = _symptoms(scan)
    out["patient_reported_symptoms"] = sym or "none recorded with this photo"
    out["ai_photo_review"] = _ai_review(scan)
    if scan.notes:
        out["patient_notes"] = scan.notes
    out["extra_views"] = len(scan.views)
    return out


def _change(a, b):
    diff = b.area_cm2 - a.area_cm2
    return {"from": {"date": _iso(a.taken_at), "area_cm2": _r(a.area_cm2)},
            "to": {"date": _iso(b.taken_at), "area_cm2": _r(b.area_cm2)},
            "difference_cm2": _r(diff), "difference_pct": _r(diff / a.area_cm2 * 100, 1),
            "days_between": (b.taken_at.date() - a.taken_at.date()).days,
            "direction": "decreased" if diff < 0 else "increased" if diff > 0 else "unchanged",
            "note": "measured observation only; does not by itself prove healing"}


# Measured area changes smaller than this are within ordinary photo-to-photo variation, so they are called "about the same".
SAME_PCT = 5.0

# photo_status key -> what it means, in words a patient understands (the record keeps the technical label too)
PLAIN_RESULT = {
    "measured": "the wound's size was measured, using a confirmed ruler or sticker scale",
    "estimated": "the wound's edges were found and its appearance (tissue colours) was analysed; no size in cm² was "
                 "recorded (that needs a ruler or sticker scale, which is optional)",
    "closure-confirmed": "a doctor or nurse confirmed that the wound has closed",
    "possible-closure": "no open wound was found where it used to be. This is only an AI suggestion: a doctor or nurse "
                        "needs to confirm it",
    "review": "the wound's edges couldn't be identified clearly, so no size was recorded",
    "not-found": "the wound couldn't be found in the photo, so no size was recorded",
}
PLAIN_NEXT_STEP = {
    "review": "open the photo's page and draw a box around the wound or trace its edge, or take a new photo in good "
              "light with the camera straight above the wound",
    "not-found": "take a new photo in good light, with the camera straight above the wound",
}
# Only for questions about the wound's size: how a size in cm² can be recorded at all.
SIZE_NEXT_STEP = ("a size in cm² is recorded only when the photo has a confirmed ruler or calibration-sticker scale; "
                  "it is optional and not needed to follow how the wound looks")

EVIDENCE_GUIDE = {
    "measured_smaller": (
        "Two or more confirmed measurements exist and the latest is smaller than the first. You may say warmly that the "
        "latest confirmed measurement is smaller, give both sizes and dates, and say this suggests the wound area has "
        "reduced. Do not say the wound is healed or that a treatment worked; their doctor or nurse confirms how it is healing."),
    "measured_larger": (
        "Two or more confirmed measurements exist and the latest is larger than the first. Say this calmly and kindly, give "
        "both sizes and dates, and suggest showing it to their doctor or nurse soon. Do not soften it into good news and do "
        "not guess the cause."),
    "measured_about_same": (
        "Two or more confirmed measurements exist and they are about the same (less than 5% apart). Say the size has stayed "
        "about the same between those dates; do not call that improvement or worsening. Their care team can judge it."),
    "one_measurement": (
        "Only one photo has a confirmed size, so sizes cannot be compared. Compare the photos' appearance from "
        "\"visual_progress\" instead (see visual_compared); mention sizes only if the patient asked about size."),
    "visual_compared": (
        "Two or more photos have an analysed appearance. Answer from \"visual_progress\": COMPARE the photos (do not "
        "describe them one by one). Name the dates compared, say in simple words what changed between the previous and the "
        "latest photo (tissue colours, and from \"ai_photo_comparison\" / \"ai_appearance_by_photo\" the edges, "
        "surrounding skin, crust or dry areas), and since the first photo when it helps. Then give the overall visual "
        "picture from \"visual_direction\" in soft words (some encouraging visual changes / some changes worth showing "
        "your nurse / a mix of changes / little visible change), as what the photos show, never as a medical conclusion "
        "or proof of healing. Do not talk about size or rulers unless the patient asked about size."),
    "visual_not_comparable": (
        "Several photos exist, but fewer than two have an analysed appearance (the wound's edges were not found in the "
        "others), so the photos cannot be compared yet. Say this simply, describe what the analysed photo shows, and say "
        "which photos could not be analysed and why (\"visual_progress.photos_not_compared\"). Never treat a photo "
        "without a found wound as healed."),
    "single_photo": ("Only one photo exists for this wound, so there is nothing to compare with yet. You may describe "
                     "what it shows (tissue colours, the AI review) and say the next photo will be compared automatically."),
    "no_photos": "No photos exist for this wound yet. Gently invite the patient to add one whenever they are ready.",
}


def _plain_photo(s, size_question=False):
    key, _label, reason = photo_status(s)
    out = {"date_taken": _iso(s.taken_at), "what_the_analysis_found": PLAIN_RESULT.get(key, key)}
    if s.excluded_from_tracking:
        out["used_for_progress"] = "no - the patient chose to keep this photo out of their progress tracking"
    if s.has_measurement:
        out["confirmed_size_cm2"] = _r(s.area_cm2)
    elif key in PLAIN_NEXT_STEP:
        out["what_would_help"] = PLAIN_NEXT_STEP[key]
    elif key == "estimated" and size_question:
        out["what_would_help"] = SIZE_NEXT_STEP
    if s.date_issue:
        out["date_taken_unconfirmed"] = True
    a = s.ai
    if a and a.get("patient_summary"):
        out["ai_description_of_this_photo"] = a["patient_summary"]
    return out


def _change_words(a, b):
    pct = (b.area_cm2 - a.area_cm2) / a.area_cm2 * 100
    word = "smaller" if pct <= -SAME_PCT else "larger" if pct >= SAME_PCT else "about_the_same"
    days = (b.taken_at.date() - a.taken_at.date()).days
    out = {"from": {"date": _iso(a.taken_at), "area_cm2": _r(a.area_cm2)},
           "to": {"date": _iso(b.taken_at), "area_cm2": _r(b.area_cm2)},
           "change_cm2": _r(b.area_cm2 - a.area_cm2), "change_pct": _r(pct, 1), "result": word, "days_between": days}
    if days >= 7 and word != "about_the_same":
        out["average_change_per_week_pct"] = _r(pct / (days / 7), 1)
    return out


def _concerns(w, scans, valid):
    """Recorded items that must be mentioned plainly in any progress answer, whatever else is good news.
    Each says where it came from; none is a diagnosis."""
    out = []
    latest = scans[-1] if scans else None
    for s in scans[-3:]:  # a warning on a recent photo still matters when the newest photo's review is quieter
        a = s.ai or {}
        src = f"AI photo review of the photo taken {_iso(s.taken_at)[:10]} (not confirmed by a clinician)"
        for f in a.get("red_flags") or []:
            out.append({"item": f, "source": src})
        if a.get("see_doctor_now"):
            out.append({"item": "the AI review suggested contacting the care team", "source": src})
    if latest is not None:
        risk = str((latest.ai or {}).get("infection_risk") or "").lower()
        if risk in ("moderate", "high"):
            out.append({"item": f"the AI review of the latest photo rated the infection risk as {risk}",
                        "source": "AI estimate only, not a diagnosis"})
        d = latest.detail
        if d is not None:
            seen = [label.lower() for key, label in SYMPTOMS if getattr(d, key)]
            if seen:
                out.append({"item": "noticed with the latest photo: " + ", ".join(seen), "source": "reported by the patient"})
            if d.pain_score is not None and d.pain_score >= 7:
                out.append({"item": f"pain {d.pain_score}/10 with the latest photo", "source": "reported by the patient"})
        st = assessment_for(latest)
        if st is not None and st.state == "possible-closure" and st.closure_status != "confirmed":
            out.append({"item": "possible closure is only an AI suggestion and has not been confirmed by a clinician",
                        "source": "AI photo analysis"})
    if len(valid) >= 2 and valid[-1].area_cm2 >= valid[-2].area_cm2 * (1 + SAME_PCT / 100):
        out.append({"item": f"the latest confirmed size ({_r(valid[-1].area_cm2)} cm²) is larger than the one before it "
                            f"({_r(valid[-2].area_cm2)} cm²)", "source": "confirmed measurements"})
    for e in sorted((e for e in w.journal_entries if e.status == "submitted"), key=lambda e: (e.when, e.id))[-1:]:
        if e.concerning:
            out.append({"item": f"journal entry of {_iso(e.entry_date)}: " + ", ".join(e.concerning),
                        "source": "reported by the patient in the Daily Wound Journal"})
    if w.treatments and w.treatments[-1].next_status == "missed":
        out.append({"item": "the last planned dressing change is marked as missed", "source": "Treatment Tracker"})
    return out


COLOURS = (("granulation_pct", "red", "healthy-looking red tissue"),
           ("slough_pct", "yellow", "yellowish soft tissue"),
           ("necrotic_pct", "dark", "dark tissue or scab/crust"),
           ("epithelial_pct", "pink", "pink new-skin-like tissue"))
# How each visible colour change reads. Red is described but not judged: more red can be healthy healing tissue
# or a wound bed that is more exposed, so it never decides the direction on its own.
_GOOD = {("epithelial_pct", 1), ("slough_pct", -1), ("necrotic_pct", -1)}
_WATCH = {("epithelial_pct", -1), ("slough_pct", 1), ("necrotic_pct", 1)}
VISUAL_DIRECTION = {
    "some_encouraging_visual_changes": "the colour changes seen are the kind that usually look encouraging "
                                       "(more pink new-skin-like tissue, or less yellow or dark tissue)",
    "some_changes_worth_showing_the_care_team": "the colour changes seen are the kind a nurse would want to look at "
                                                "(less pink new-skin-like tissue, or more yellow or dark tissue)",
    "mixed_visual_changes": "some changes look encouraging and some are worth showing the care team",
    "little_visible_change": "no colour changed by 10 points or more: the appearance looks about the same",
    "only_red_tissue_changed": "only the share of red tissue changed; on its own that is not judged either way",
}


def _pct(v):
    return int(round(v)) if isinstance(v, (int, float)) else None


def _colour_changes(older, newer):
    out = []
    for key, name, words in COLOURS:
        a, b = getattr(older, key), getattr(newer, key)
        if a is None or b is None:
            continue
        d = b - a
        out.append({"colour": name, "means": words, "from_pct": _pct(a), "to_pct": _pct(b), "change_points": _pct(d),
                    "visible_change": abs(d) >= TISSUE_CHANGE_PTS})
    return out


def visual_direction(older, newer):
    """A cautious, rule-based reading of the colour changes between two analysed photos (same 10-point threshold as
    the Healing Progress page). It describes appearance only: never healing, infection or size."""
    good = watch = red = False
    for key, _name, _words in COLOURS:
        a, b = getattr(older, key), getattr(newer, key)
        if a is None or b is None or abs(b - a) < TISSUE_CHANGE_PTS:
            continue
        sign = 1 if b > a else -1
        good |= (key, sign) in _GOOD
        watch |= (key, sign) in _WATCH
        red |= key == "granulation_pct"
    if good and watch:
        return "mixed_visual_changes"
    if good:
        return "some_encouraging_visual_changes"
    if watch:
        return "some_changes_worth_showing_the_care_team"
    return "only_red_tissue_changed" if red else "little_visible_change"


def _ai_comparison(newer, older):
    """The AI photo review's own side-by-side comparison of these two photos, if it was made against this older photo."""
    cw = (newer.ai or {}).get("comparison_with_previous") or {}
    if not cw or cw.get("previous_scan_id") != older.id:
        return None
    out = {k: cw.get(k) for k in ("visible_changes", "patient_summary", "limitations") if cw.get(k)}
    if out:
        out["source"] = "AI photo review comparing the two photos side by side (not confirmed by a clinician)"
    return out or None


def _pair(older, newer, nos):
    d = {"previous_photo": {"photo_no": nos[older.id], "date_taken": _iso(older.taken_at)},
         "later_photo": {"photo_no": nos[newer.id], "date_taken": _iso(newer.taken_at)},
         "days_between": (newer.taken_at.date() - older.taken_at.date()).days,
         "tissue_colour_changes": _colour_changes(older, newer)}
    direction = visual_direction(older, newer)
    d["visual_direction"] = {"result": direction, "means": VISUAL_DIRECTION[direction]}
    ai_cmp = _ai_comparison(newer, older)
    if ai_cmp:
        d["ai_photo_comparison"] = ai_cmp
    return d


def _appearance(s):
    a = s.ai or {}
    keep = {k: a.get(k) for k in ("wound_bed", "wound_edges", "periwound_skin", "exudate", "healing_stage") if a.get(k)}
    return keep or None


def visual_summary(w):
    """How the wound's appearance changed across its photos, from the same stored analyses the Healing Progress page
    shows (tissue-colour shares of photos with a validated outline, in capture order). No size, no ruler needed."""
    vp = visual_progress(w, width=10, height=10)
    scans = sorted(w.scans, key=lambda s: (s.taken_at, s.id))
    nos = {s.id: i + 1 for i, s in enumerate(scans)}
    pts = [p["scan"] for p in vp["points"]]
    out = {"what_this_is": ("tissue colour shares inside the wound outline, estimated by the photo analysis (not a lab "
                            "test, not a size); the same values as the Healing Progress page"),
           "analysed_photos": [{"photo_no": nos[s.id], "date_taken": _iso(s.taken_at),
                                "tissue_colour_pct": {name: _pct(getattr(s, key)) for key, name, _ in COLOURS}}
                               for s in (pts if len(pts) <= 12 else pts[:1] + pts[-11:])],
           "photos_not_compared": [{"photo_no": k["number"], "date_taken": _iso(k["scan"].taken_at), "reason": k["reason"]}
                                   for k in vp["skipped"]] or "none"}
    if len(pts) >= 2:
        out["tracked_over_days"] = vp["days"]
        out["latest_vs_previous"] = _pair(pts[-2], pts[-1], nos)
        if len(pts) > 2:
            out["latest_vs_first"] = _pair(pts[0], pts[-1], nos)
            out["each_step"] = [{"from": f"photo {nos[a.id]} ({_iso(a.taken_at)[:10]})",
                                 "to": f"photo {nos[b.id]} ({_iso(b.taken_at)[:10]})",
                                 "visual_direction": visual_direction(a, b)}
                                for a, b in list(zip(pts, pts[1:]))[-6:]]
        out["visual_direction"] = out["latest_vs_previous"]["visual_direction"]
        out["limits"] = ("lighting, camera angle, distance and how the outline was drawn change these colour estimates; "
                         "photos alone cannot confirm healing or rule out infection")
    appearance = [{"photo_no": nos[s.id], "date_taken": _iso(s.taken_at), **_appearance(s)} for s in pts[-3:] if _appearance(s)]
    if appearance:
        out["ai_appearance_by_photo"] = appearance  # for edges, surrounding skin, crust: compare, don't list one by one
    return out


def _infection_risk(scans):
    """The latest AI-reviewed photo's infection-risk estimate, exactly as stored, with its source."""
    for s in reversed(scans):
        a = s.ai or {}
        risk = str(a.get("infection_risk") or "").strip().lower()
        if risk:
            return {"rating": risk, "photo_date": _iso(s.taken_at),
                    "is_latest_photo": s is scans[-1],
                    "source": "AI estimate from the photo review only; not a diagnosis and not confirmed by a clinician",
                    "clinician_confirmed": False}
    return "no AI infection-risk estimate recorded"


def healing_progress(w, size_question=False):
    """What can honestly be said about this wound's progress, from saved records only.

    Photos are ordered by capture date. Sizes are compared only between photos with a confirmed physical
    measurement; everything else (AI descriptions, patient-reported symptoms) is kept separate and labelled."""
    scans = sorted(w.scans, key=lambda s: (s.taken_at, s.id))
    valid = [s for s in scans if s.measured]
    out = {"wound_code": wound_code(w.id), "photos_in_order": len(scans)}
    visual = visual_summary(w) if scans else None
    if not scans:
        evidence = "no_photos"
    else:
        out["first_photo"] = _plain_photo(scans[0], size_question)
        if len(scans) > 1:
            out["latest_photo"] = _plain_photo(scans[-1], size_question)
            out["tracking_since"] = {"first_photo": _iso(scans[0].taken_at), "latest_photo": _iso(scans[-1].taken_at),
                                     "days": (scans[-1].taken_at.date() - scans[0].taken_at.date()).days}
        out["visual_progress"] = visual
        if len(valid) >= 2:
            overall = _change_words(valid[0], valid[-1])
            out["confirmed_size_first_vs_latest"] = overall
            if len(valid) > 2:
                out["confirmed_size_previous_vs_latest"] = _change_words(valid[-2], valid[-1])
            evidence = {"smaller": "measured_smaller", "larger": "measured_larger"}.get(overall["result"], "measured_about_same")
            if not scans[-1].measured:
                out["newest_photo_has_no_confirmed_size"] = (
                    f"The newest photo ({_iso(scans[-1].taken_at)}) has no confirmed size, so the comparison above ends at "
                    f"the latest MEASURED photo ({_iso(valid[-1].taken_at)}). Say this; do not present it as today's size.")
        elif len(valid) == 1:
            evidence = "one_measurement"
            out["only_confirmed_size"] = {"date": _iso(valid[0].taken_at), "area_cm2": _r(valid[0].area_cm2)}
        elif len(scans) == 1:
            evidence = "single_photo"
        else:
            evidence = "visual_compared" if len(visual["analysed_photos"]) >= 2 else "visual_not_comparable"
    out["evidence"] = evidence
    out["how_to_answer"] = EVIDENCE_GUIDE[evidence]
    if evidence.startswith("measured") and visual and len(visual["analysed_photos"]) >= 2:
        out["how_to_answer"] += (" Also compare the photos' appearance from \"visual_progress\" (see its visual_direction), "
                                 "kept separate from the sizes.")
    if scans:
        out["latest_ai_infection_risk"] = _infection_risk(scans)
    if w.status == "healed":
        out["wound_marked_closed"] = "This wound is marked as closed in the record."
    concerns = _concerns(w, scans, valid)
    lv = (visual or {}).get("latest_vs_previous")
    if lv and lv["visual_direction"]["result"] in ("some_changes_worth_showing_the_care_team", "mixed_visual_changes"):
        moved = [f"{c['colour']} {c['from_pct']}% → {c['to_pct']}%" for c in lv["tissue_colour_changes"]
                 if c["visible_change"] and c["colour"] != "red"]
        concerns.append({"item": f"in the latest photo ({lv['later_photo']['date_taken'][:10]}) compared with the previous "
                                 f"one: {', '.join(moved)}",
                         "source": "colour estimate from the photo analysis (lighting and angle can affect it)"})
    out["concerns_to_mention"] = concerns or "none flagged in the record (do not present this to the patient as reassurance)"
    out["speed"] = ("WoundScan AI does not judge whether healing is fast or slow. If asked, say how long the wound has "
                    "been tracked and what changed over that time (visual changes, and measured change only if confirmed "
                    "sizes exist), then say their doctor or nurse can judge whether that pace is as expected.")
    return out


def wound_in_question(text, wounds):
    """The wound a question names (by code, name or location words), or None if it names none or is ambiguous."""
    low = (text or "").lower()
    if not low or not wounds:
        return None
    for w in wounds:
        if re.search(rf"\bw-?0*{w.id}\b", low):
            return w
    scores = {}
    for w in wounds:
        words = set(re.findall(r"[^\W\d_]{3,}", f"{w.label or ''} {w.location or ''}".lower())) - {"wound", "the", "and"}
        scores[w.id] = sum(1 for word in words if re.search(rf"\b{re.escape(word)}", low))
    best = max(scores.values())
    top = [w for w in wounds if scores[w.id] == best]
    return top[0] if best and len(top) == 1 else None


def _wound(w, topics):
    scans = sorted(w.scans, key=lambda s: (s.taken_at, s.id))  # main check-ins, ordered by capture date
    valid = [s for s in scans if s.measured]
    nos = {s.id: i + 1 for i, s in enumerate(scans)}
    out = {"wound_code": wound_code(w.id), "name": w.label, "location": w.location, "type": w.etiology,
           "onset_date": _iso(w.onset_date), "status": "closed" if w.status == "healed" else "active",
           "registered": _iso(w.created_at),
           "healing_progress": healing_progress(w, size_question="measurement" in topics),
           "photos": {"check_ins": len(scans), "images_including_extra_views": len(w.all_scans),
                      "with_physical_measurement": len(valid), "without_physical_measurement": len(scans) - len(valid)}}
    out["valid_measurements"] = [{"photo_no": nos[s.id], "date": _iso(s.taken_at), "area_cm2": _r(s.area_cm2),
                                  "length_cm": _r(s.length_cm, 1), "width_cm": _r(s.width_cm, 1)} for s in valid]
    changes = {}
    if len(valid) >= 2:
        changes["latest_vs_previous"] = _change(valid[-2], valid[-1])
        changes["latest_vs_initial"] = _change(valid[0], valid[-1])
    out["measurement_changes"] = changes or ("no size comparison (fewer than two photos have a confirmed scale); "
                                             "use healing_progress.visual_progress for how the wound's appearance changed")
    if scans:
        detail_all = topics & {"photo", "progress", "measurement", "symptoms"}
        keep = scans if len(scans) <= 16 else scans[:1] + scans[-15:]
        out["check_in_photos"] = [_photo(s, nos[s.id], detail=bool(detail_all) or s is scans[-1] or s is scans[0],
                                         size_question="measurement" in topics) for s in keep]
        if len(keep) < len(scans):
            out["check_in_photos_note"] = f"{len(scans) - len(keep)} older photos left out to keep this short"
    else:
        out["check_in_photos"] = "no photos uploaded for this wound yet"
    if topics & {"treatment", "dressing", "progress", "symptoms"}:
        out["treatment_and_dressing_log"] = [
            {k: v for k, v in {"date": _iso(t.applied_on), "event": t.event_label, "product": t.dressing_type or t.product,
             "exudate": t.exudate, "pain_0_to_10": t.pain_score, "infection_signs_noted": bool(t.infection_signs),
             "changed_by": t.performed_by, "observations": t.observations, "notes": t.notes,
             "next_dressing_date_saved": _iso(t.next_due),
             "planned_change_missed": True if t.next_status == "missed" else None}.items() if v is not None}
            for t in w.treatments] or "no dressing entries recorded"
        today = date.today()
        out["treatments"] = [
            {k: v for k, v in {
                "name": t.name, "category": t.category_label, "start_date": _iso(t.start_date), "status": t.status(today)[1],
                "expected_end": _iso(t.expected_end), "completed_on": _iso(t.completed_on), "clinician": t.clinician,
                "review_date": _iso(t.review_date), "description": t.description, "how_often": t.frequency,
                "care_instructions": t.instructions, "notes": t.notes,
                "source": "patient-entered from their care team's instructions (not clinician-verified)"}.items() if v is not None}
            for t in Treatment.query.filter_by(wound_id=w.id, archived=False).order_by(Treatment.start_date)]             or "no treatment records saved (WoundScan AI never chooses treatments)"
    out["last_dressing_event"] = ({"date": _iso(w.treatments[-1].applied_on), "event": w.treatments[-1].event}
                                  if w.treatments else "none recorded")
    return out


def _report_prescriptions(wounds, reports):
    """The "Prescription" page of each wound's latest report that has one, wound by wound (reports newest first).
    Only the patient's own wounds and reports are passed in. A wound without such a report says so."""
    out = []
    for w in wounds:
        entry = {"wound": w.label, "wound_code": wound_code(w.id)}
        for r in reports:
            if r.wound_id != w.id:
                continue
            ds = (r.data or {}).get("demo_section") or {}
            if ds.get("format") not in (2, 3):
                continue
            entry.update({
                "from_report": r.report_no, "report_generated": _iso(r.created_at), "page_title": ds.get("title"),
                "medicines": [{k: i.get(k) for k in ("name", "strength", "dosage", "frequency", "duration")}
                              for i in ds.get("items") or []],
                "general_instructions": ds.get("instructions") or [],
                "printed_note": ds.get("demo_note") or ds.get("disclaimer"),
                "what_it_is": ("the demonstration prescription page printed in this wound's report; not prescribed for "
                               "the patient by any clinician, so it must not be followed")})
            break
        else:
            entry["status"] = ("no report with a prescription page yet for this wound: generate a report in Medical "
                               "Reports to get one")
        out.append(entry)
    return out or "no wounds registered yet"


def _report(r, latest, detail):
    snap = r.data
    out = {"report_no": r.report_no, "wound_code": wound_code(r.wound_id), "version": r.version,
           "generated": _iso(r.created_at), "latest_for_wound": latest,
           "clinician_review": ({"status": "reviewed", "reviewer": r.reviewer_name, "reviewed_at": _iso(r.reviewed_at),
                                 "comments": r.review_comments} if r.review_status == "reviewed" else "not reviewed by a clinician yet")}
    if r.review_status != "reviewed":
        out["review_note"] = ("This report is awaiting clinician review. Never say a doctor or nurse has reviewed or "
                              "approved it; its AI observations are not clinician findings.")
    if not detail:
        return out
    c = snap.get("counts") or {}
    out["contents"] = {
        "photos_in_report": c.get("photos"), "photos_with_valid_measurement": c.get("valid"),
        "valid_measurements": [{"date": m.get("date"), "area_cm2": _r(m.get("area_cm2")), "length_cm": _r(m.get("length_cm"), 1),
                                "width_cm": _r(m.get("width_cm"), 1)} for m in snap.get("measurements") or []],
        "first_vs_last_valid": ({"first": {"date": snap["comparison"]["first"]["taken_at"], "area_cm2": _r(snap["comparison"]["first"]["area_cm2"])},
                                 "last": {"date": snap["comparison"]["last"]["taken_at"], "area_cm2": _r(snap["comparison"]["last"]["area_cm2"])},
                                 "difference_cm2": _r(snap["comparison"]["diff_cm2"]), "difference_pct": _r(snap["comparison"]["diff_pct"], 1),
                                 "days": snap["comparison"]["days"]} if snap.get("comparison") else None),
        "photo_results": [{"photo_no": p.get("index"), "captured": p.get("taken_at"), "result": p.get("status_label")}
                          for p in snap.get("photos") or []],
        "treatment_entries": len(snap.get("treatments") or []),
        "treatments": [{"date": t.get("date"), "event": t.get("event"), "product": t.get("product")} for t in snap.get("treatments") or []][-10:],
        "medications": {k: [m.get("name") for m in v] for k, v in (snap.get("medications") or {}).items()},
        "prescriptions": ("verified by a clinician: " + ", ".join(m.get("name") or "?" for m in (snap.get("medications") or {}).get("verified") or [])
                          if (snap.get("medications") or {}).get("verified")
                          else "no prescription verified by a clinician is recorded in this report"),
        "summary_paragraphs": (snap.get("summary") or {}).get("paragraphs") or rule_based_summary(snap),
        "summary_source": (snap.get("summary") or {}).get("source") or "Rule-based summary generated from the recorded data",
        "missing_information": snap.get("missing") or [],
    }
    if "demo_section" in snap:
        ds = snap["demo_section"]
        if ds.get("format") == 3:
            out["contents"]["demo_prescription_section"] = {
                "title": ds.get("title"), "label": ds.get("demo_note"),
                "entries": ds.get("items"), "general_instructions": ds.get("instructions"),
                "what_it_is": ("a demonstration prescription printed in the report to show how a prescription looks; "
                               "the medicines and doses were not prescribed for this patient by any clinician and must "
                               "not be followed; only the patient's own doctor can prescribe"),
                "is_real_prescription": False}
        elif ds.get("format") == 2:
            out["contents"]["demo_prescription_section"] = {
                "title": ds.get("title"), "label": ds.get("disclaimer"), "note": ds.get("note"),
                "placeholder_entries": [i.get("name") for i in ds.get("items") or []],
                "fictional_sample_rows": ds.get("items"),
                "strength_dosage_frequency_duration": ("fictional sample values marked '(sample)' (or blank in older "
                                                       "reports); never real dosing and never to be followed"),
                "general_instructions": ds.get("instructions"),
                "is_real_prescription": False}
        else:
            out["contents"]["demo_prescription_section"] = {
                "title": ds.get("title"), "label": ds.get("disclaimer"), "purpose": ds.get("purpose"),
                "sample_guidance_topics": [g.get("topic") for g in ds.get("guidance") or []],
                "items": (ds.get("demo_items") or {}).get("items"),
                "note": "sample general guidance for demonstration only; not a prescription and not advice for this patient"}
    elif "demo_prescription" in snap:
        demo = snap.get("demo_prescription")
        out["contents"]["demo_prescription_section"] = (
            {"label": demo.get("label"), "purpose": demo.get("purpose"), "items": demo.get("items")} if demo
            else "the report has a Demo Prescription section saying no demo prescription was added")
    mt = snap.get("med_treatment")
    if mt is None:
        out["contents"]["medicine_and_treatment_history"] = ("this report version was made before the Medicine & Treatment "
                                                             "History section existed; its medicines and treatments are listed above")
    elif mt.get("empty"):
        out["contents"]["medicine_and_treatment_history"] = mt.get("empty_message")
    else:
        out["contents"]["medicine_and_treatment_history"] = {
            "summary": mt.get("summary"),
            "medications": [{k: m.get(k) for k in ("name", "category", "dosage", "frequency", "start_date", "end_date", "status",
                                                   "prescriber", "adherence", "instructions", "source") if m.get(k)}
                            for m in mt.get("medications") or []],
            "treatments": [{k: t.get(k) for k in ("name", "type", "frequency", "start_date", "completed_on", "status", "clinician",
                                                  "instructions", "source") if t.get(k)} for t in mt.get("treatments") or []],
            "recent_dressing_changes": [{k: x.get(k) for k in ("date", "event", "dressing", "performed_by") if x.get(k)}
                                        for x in (mt.get("dressings") or [])[-6:]],
            "clinician_reviewed_recommendations": mt.get("recommendations") or "none saved",
            "ai_generated_guidance_in_report": mt.get("ai_guidance"),
            "missing_treatment_information": mt.get("missing") or [],
        }
    return out


def _journal(patient, limit=8):
    """Latest Daily Wound Journal entries (patient-reported, submitted only)."""
    es = JournalEntry.query.filter_by(patient_id=patient.id, status="submitted").all()
    es.sort(key=lambda e: (e.when, e.id), reverse=True)
    if not es:
        return "no journal entries written yet"
    out = []
    for e in es[:limit]:
        item = {"date": _iso(e.entry_date), "wound": e.wound.label, "source": "patient-reported journal entry"}
        if e.pain is not None:
            item["pain_0_to_10"] = e.pain
        if e.discomfort:
            item["discomfort"] = e.discomfort
        rep = {label: sl for _, label, _, sl in e.answered()}
        if rep:
            item["reported_changes"] = rep
        for k in ("observation", "concerns", "doctor_questions"):
            v = getattr(e, k)
            if v:
                item[k] = v[:400]
        out.append(item)
    return {"total_entries": len(es), "latest": out}


def _care_reminders(patient):
    """The patient's own Care Reminders as scheduled (from app/reminders.py): what is coming up, what is awaiting their
    confirmation and the recorded completion. Schedules are patient-entered; the assistant may explain them, never change them."""
    from datetime import timedelta

    from .reminders import consistency, needs_attention, now_for, occurrences

    now = now_for(patient)
    today = now.date()
    occs = occurrences(patient, today - timedelta(days=60), today + timedelta(days=14))
    if not occs:
        return "no care reminders scheduled"

    def item(o):
        return {"title": o.title, "category": o.kind_label, "date": _iso(o.on), "time": o.time or "any time that day",
                "wound": o.wound.label if o.wound else "not linked to a wound", "status": o.label(now),
                "repeats": o.r.repeat_label if o.r.repeats else "one-off",
                "schedule_source": ("patient-entered from their care team's instructions" if o.r.source == "care_team"
                                    else "patient's own reminder"), "rescheduled": o.moved}

    c = consistency(occs, now)
    return {
        "now": now.isoformat(timespec="minutes"),
        "today": [item(o) for o in occs if o.on == today][:12] or "nothing scheduled today",
        "next_7_days": [item(o) for o in occs if today < o.on <= today + timedelta(days=7) and o.state(now) != "cancelled"][:15]
                       or "nothing scheduled in the next 7 days",
        "awaiting_confirmation": [item(o) for o in needs_attention(occs, now)][:10] or "none",
        "completed_last_7_days": [item(o) for o in occs if o.state(now) == "done"
                                  and today - timedelta(days=7) <= o.on <= today][-10:] or "none marked done",
        "recorded_completion_last_7_days": (f"{c['week']['done']} of {c['week']['total']} scheduled activities marked done"
                                            if c["week"]["total"] else "no activities were due"),
        "note": ("Awaiting confirmation means the patient has not marked it done; it does not mean it was missed. Completion "
                 "is recorded activity, not a measure of healing. Do not create, change or suggest medication or dressing "
                 "schedules; the patient manages them in Care Reminders."),
    }


def _recent_activity(patient, wounds):
    """When the patient last added things, so the assistant can thank them or gently invite a new check-in."""
    now = datetime.now()
    photos = [s for w in wounds for s in w.scans]
    out = {}
    if photos:
        last = max(photos, key=lambda s: (s.created_at or s.taken_at, s.id))
        added = last.created_at or last.taken_at
        days = (now.date() - added.date()).days
        out["last_photo_added"] = {"date": _iso(added), "days_ago": days, "wound_code": wound_code(last.wound_id)}
        if days <= 1:
            out["note"] = ("A photo was added in the last day: you may thank the patient for keeping their record up to date, once per conversation (not if you already did earlier in this conversation).")
        elif days >= 7:
            out["note"] = ("No photo for a week or more. If it fits the question, gently say they can add a new photo "
                           "whenever they are ready; never scold.")
    else:
        out["last_photo_added"] = "no photos yet"
    entries = [e for w in wounds for e in w.journal_entries if e.status == "submitted"]
    if entries:
        out["last_journal_entry"] = _iso(max(e.entry_date for e in entries))
    return out


def patient_context(patient, topics, question="", earlier=""):
    """The signed-in patient's own record, trimmed to what the question needs. No name, no MRN."""
    if patient is None:
        return {"patient": "no patient profile has been created yet", "wounds": "none registered"}
    topics = topics or ALL_TOPICS
    h = patient.history
    profile = {"age": patient.age, "sex": patient.sex, "diabetic": bool(patient.diabetic)}
    if h and (h.conditions or h.allergies or h.other):
        profile["recorded_conditions"] = h.conditions or "not recorded"
        profile["recorded_allergies"] = h.allergies or "not recorded"
        if h.other:
            profile["other_history"] = h.other
    else:
        profile["medical_history"] = "no conditions or allergies recorded"
    wounds = list(patient.wounds)
    ctx = {"profile": profile}
    focus = wound_in_question(question, wounds) or wound_in_question(earlier, wounds)  # follow-ups: "and that one?"
    if len(wounds) == 1:
        ctx["wound_in_question"] = f"{wound_code(wounds[0].id)} (the patient's only wound)"
    elif focus is not None:
        ctx["wound_in_question"] = f"{wound_code(focus.id)} ({focus.label}), named in the question"
    elif wounds:
        ctx["wound_in_question"] = (f"not clear: the patient has {len(wounds)} wounds. Answer for each wound separately, "
                                    "by its name, or kindly ask which wound they mean. Never mix photos or "
                                    "measurements of different wounds.")
    ctx["wounds"] = [_wound(w, topics) for w in wounds] or "no wounds registered yet"
    ctx["daily_wound_journal"] = _journal(patient)
    ctx["recent_activity"] = _recent_activity(patient, wounds)
    if topics & {"medication", "treatment", "profile", "report"}:
        meds = [m for m in patient.medications if not m.archived]
        ctx["medications"] = [{"name": m.name, "type": m.category_label, "dosage": m.dosage, "frequency": m.frequency,
                               "duration": m.duration, "route": m.route, "start_date": _iso(m.start_date),
                               "end_date": _iso(m.end_date), "status": m.course_status()[1],
                               "status_from_saved_dates": m.status()[1],
                               "how_the_patient_says_they_take_it": m.adherence_label or "not recorded",
                               "wound": m.wound.label if m.wound else "not linked to a wound",
                               "prescriber": m.prescriber, "instructions": m.instructions,
                               "source": "prescription verified by a clinician" if m.verified else "patient-reported, not verified"}
                              for m in meds] or "no medicines recorded"
        verified = [m.name for m in meds if m.verified]
        ctx["prescription_status"] = (f"real prescription recorded and verified by a clinician: {', '.join(verified)}"
                                      if verified else "no real prescription: no medicine recorded and verified by a clinician")
        from . import demo_rx
        from .settings import demo_mode_on

        if demo_mode_on(patient):
            demos = demo_rx.demos_for(patient)
            ctx["demo_prescription"] = ([demo_rx.demo_json(d) for d in demos[:3]] if demos
                                        else "none added (Demo Mode is on: a sample can be added in Treatment Tracker > Medications)")
        else:
            ctx["demo_prescription"] = ("not available: Demo Mode is off (real patient mode). Only real prescriptions "
                                        "apply. Demo Mode can be turned on in Settings > Privacy for a demonstration.")
    if topics & {"treatment", "dressing", "medication", "progress", "reminder"}:
        ctx["care_reminders"] = _care_reminders(patient)
    reports = MedicalReport.query.filter_by(patient_id=patient.id).order_by(MedicalReport.created_at.desc(),
                                                                           MedicalReport.id.desc()).all()
    if topics & {"medication", "treatment", "report"}:
        ctx["report_prescriptions"] = _report_prescriptions(wounds, reports)
    if reports:
        seen, out = {}, []
        for r in reports:  # newest first; full contents for the latest two of each wound
            n = seen.get(r.wound_id, 0)
            seen[r.wound_id] = n + 1
            out.append(_report(r, latest=n == 0, detail=("report" in topics and n < 2) or (n == 0 and "progress" in topics)))
        ctx["medical_reports"] = out[:12]
    else:
        ctx["medical_reports"] = "no medical reports have been generated yet"
    return ctx


# --------------------------------------------------------------------------- honesty check on replies

_SUBJ = r"\b(?:your wound|the wound|your (?:\w+ )?(?:ulcer|cut|sore|burn)|it)(?:'s|\s+(?:is|has|has been|seems(?: to be)?|appears(?: to be)?|looks(?: to be)?|is now|now looks))\s+"
_HEALING_CLAIM = re.compile(_SUBJ + r"(?:healing(?: well| nicely| quickly| fast| properly)?|improving|getting (?:better|worse)|"
                            r"recovering|infected)\b", re.I)
_SMALLER_CLAIM = re.compile(_SUBJ + r"(?:getting |gotten |become |got )?(?:smaller|shrinking|shrunk)\b", re.I)
_HEALED_CLAIM = re.compile(_SUBJ + r"(?:(?:fully|completely|now) )?(?:healed|closed)\b|\b(?:fully|completely) healed\b", re.I)
_LOOKS = re.compile(r"\b(?:looks?|looking|appears?|seems?)\b.*\b(?:healing|better|improving)\b|\b(?:photos?|pictures?)\b", re.I)
_NEVER_OK = re.compile(r"\b(?:worse|infected|infection|healed|closed)\b", re.I)
_HEDGE = re.compile(r"\b(?:not|no|never|cannot|can't|couldn't|isn't|hasn't|don't|doesn't|whether|if|how|unable|unclear|"
                    r"confirm|judge|tell you|check)\b|n't\b", re.I)


def overclaims(text, context):
    """Healing claims in an (English) reply that the patient's record does not support. Hedged sentences
    ("only your nurse can confirm whether it is healing") are fine; only plain assertions count."""
    wounds = context.get("wounds") if isinstance(context, dict) else None
    wounds = wounds if isinstance(wounds, list) else []
    evidence = {(w.get("healing_progress") or {}).get("evidence") for w in wounds}
    closed = any(w.get("status") == "closed" or "confirmed that the wound has closed" in json.dumps(w.get("healing_progress"))
                 for w in wounds)
    # "From your photos, your wound looks like it is healing" is allowed when the photos themselves show encouraging
    # changes: it describes how the photos look, not a medical conclusion. "Worse", "infected" and "healed" never are.
    encouraging = any("some_encouraging_visual_changes" in json.dumps(w.get("healing_progress"), default=str) for w in wounds)
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if _HEDGE.search(sentence):
            continue
        looks = encouraging and _LOOKS.search(sentence) and not _NEVER_OK.search(sentence)
        for rx, allowed in ((_HEALING_CLAIM, bool(looks)), (_SMALLER_CLAIM, "measured_smaller" in evidence), (_HEALED_CLAIM, closed)):
            m = rx.search(sentence)
            if m and not allowed:
                found.append(m.group(0).strip())
    return found


HONESTY_RULE = (" Your previous draft said {claims}, which the patient's record does not support. Rewrite it: follow "
                "healing_progress.how_to_answer, report only confirmed measurements and recorded observations with their "
                "source, and say that their doctor or nurse can confirm how the wound is healing.")


# --------------------------------------------------------------------------- medication safety check on replies

# Medicines a reply must never bring up unless the patient's record (or their own question) already names them.
# Not exhaustive: it catches the antibiotics, painkillers and other prescription medicines most often suggested
# for wounds. Anything it misses is still covered by the prompt rules and the dose/instruction checks below.
KNOWN_DRUGS = (
    "amoxicillin", "amoxycillin", "augmentin", "co-amoxiclav", "clavulanate", "ampicillin", "penicillin", "flucloxacillin",
    "dicloxacillin", "cephalexin", "cefalexin", "cefuroxime", "cefixime", "ceftriaxone", "cefadroxil", "ciprofloxacin",
    "levofloxacin", "ofloxacin", "moxifloxacin", "clindamycin", "doxycycline", "minocycline", "metronidazole",
    "azithromycin", "clarithromycin", "erythromycin", "cotrimoxazole", "co-trimoxazole", "trimethoprim",
    "sulfamethoxazole", "linezolid", "vancomycin", "gentamicin", "mupirocin", "fusidic acid", "neomycin", "bacitracin",
    "polymyxin", "silver sulfadiazine", "nitrofurantoin", "ibuprofen", "diclofenac", "naproxen", "aceclofenac",
    "paracetamol", "acetaminophen", "tramadol", "codeine", "morphine", "oxycodone", "aspirin", "ketorolac", "nimesulide",
    "metformin", "insulin", "glimepiride", "gliclazide", "sitagliptin", "prednisolone", "prednisone", "dexamethasone",
    "hydrocortisone", "betamethasone", "clotrimazole", "fluconazole", "warfarin", "clopidogrel", "heparin",
    "pentoxifylline", "cilostazol",
)
_DOSE = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|g|ml|units?|iu)\b", re.I)
_PRESCRIBE = re.compile(
    r"\b(?:start|begin|stop|discontinue|increase|reduce|decrease|double|skip|switch(?: to)?|take|use|apply)\s+"
    r"(?:taking\s+|using\s+)?(?:an?\s+|some\s+|your\s+|the\s+|more\s+|less\s+)?(?:[\w-]+\s+){0,2}?"
    r"(?:antibiotics?|medicines?|medications?|tablets?|pills?|doses?|painkillers?|creams?|ointments?)\b", re.I)
_REFERRED = re.compile(r"\b(?:doctor|nurse|pharmacist|care team|clinician|prescriber|prescribed|as (?:directed|instructed)|"
                       r"instructions|not|never|without)\b|n't\b", re.I)


def unsafe_medication_advice(text, context, question=""):
    """Reasons a reply would act like a prescription: a medicine or dose that isn't in the patient's record or
    question, or an instruction to start, stop or change a medicine that doesn't defer to their clinician."""
    known = (json.dumps(context, ensure_ascii=False, default=str) + " " + (question or "")).lower()
    flat = re.sub(r"\s+", "", known)
    low = (text or "").lower()
    issues = []
    for drug in KNOWN_DRUGS:
        if re.search(rf"\b{re.escape(drug)}\b", low) and drug not in known:
            issues.append(f"names a medicine that is not in the record: {drug}")
    for m in _DOSE.finditer(text or ""):
        if re.sub(r"\s+", "", m.group(0).lower()) not in flat:
            issues.append(f"gives a dose that is not in the record: {m.group(0)}")
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if _PRESCRIBE.search(sentence) and not _REFERRED.search(sentence):
            issues.append(f"tells the patient to change a medicine: {sentence.strip()[:80]}")
    return issues


MED_SAFETY_RULE = (" Your previous draft {issues}. Never name a medicine or a dose that is not in the patient's record, and "
                   "never tell the patient to start, stop or change any medicine. Explain only the medicines recorded, "
                   "exactly as recorded, and say that medicine decisions are made by their doctor, nurse or pharmacist.")
MED_FALLBACK = {
    "hi": ("माफ़ कीजिए, कौन सी दवा कितनी लेनी है, इस पर मैं सलाह नहीं दे सकता। यह आपके डॉक्टर, नर्स या फ़ार्मासिस्ट "
           "तय करेंगे। आपके रिकॉर्ड में सेव की गई दवाओं और इलाज के बारे में मैं समझा सकता हूँ।"),
    "en": ("I'm sorry, I can't give advice about which medicines to take or how much. Your doctor, nurse or pharmacist "
           "is the right person to decide that. I can explain the medicines and treatments saved in your records, if you'd like."),
    "ta": ("மன்னிக்கவும், எந்த மருந்தை எவ்வளவு எடுக்க வேண்டும் என்று என்னால் ஆலோசனை சொல்ல முடியாது. அதை உங்கள் மருத்துவர், "
           "செவிலியர் அல்லது மருந்தாளர் தான் முடிவு செய்ய வேண்டும். உங்கள் பதிவுகளில் உள்ள மருந்துகள் மற்றும் சிகிச்சைகளை நான் விளக்க முடியும்."),
    "te": ("క్షమించండి, ఏ మందు ఎంత తీసుకోవాలో నేను సలహా ఇవ్వలేను. దాన్ని మీ డాక్టర్, నర్సు లేదా ఫార్మసిస్ట్ నిర్ణయించాలి. "
           "మీ రికార్డుల్లో ఉన్న మందులు మరియు చికిత్సలను నేను వివరించగలను."),
    "kn": ("ಕ್ಷಮಿಸಿ, ಯಾವ ಔಷಧವನ್ನು ಎಷ್ಟು ತೆಗೆದುಕೊಳ್ಳಬೇಕು ಎಂದು ನಾನು ಸಲಹೆ ನೀಡಲಾರೆ. ಅದನ್ನು ನಿಮ್ಮ ವೈದ್ಯರು, ನರ್ಸ್ ಅಥವಾ ಫಾರ್ಮಸಿಸ್ಟ್ "
           "ನಿರ್ಧರಿಸಬೇಕು. ನಿಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿರುವ ಔಷಧಗಳು ಮತ್ತು ಚಿಕಿತ್ಸೆಗಳನ್ನು ನಾನು ವಿವರಿಸಬಲ್ಲೆ."),
}


def safe_reply(text, context, question, ask, lang):
    """Apply the medication-safety check: one rewrite, then the safe fallback. Returns (text, model_or_None, flagged)."""
    issues = unsafe_medication_advice(text, context, question)
    if not issues:
        return text, None, False
    text2, model2 = ask(MED_SAFETY_RULE.format(issues="; ".join(issues[:3])))
    if not unsafe_medication_advice(text2, context, question):
        return text2, model2, True
    current_app.logger.warning("chat reply replaced by the medication-safety fallback: %s", "; ".join(issues[:3]))
    fallback = MED_FALLBACK.get(lang, MED_FALLBACK["en"])
    demos = context.get("demo_prescription") if isinstance(context, dict) else None
    if isinstance(demos, list) and demos:  # never hide the demo the patient asked about behind a refusal
        from . import demo_rx

        fallback += "\n\n" + context.get("prescription_status", "") + ".\n\n" + demo_rx.text_block(demos[0])
    elif lang == "en" and isinstance(context, dict) and isinstance(context.get("report_prescriptions"), list):
        pages = [p for p in context["report_prescriptions"] if p.get("medicines")]
        if pages:  # still show the report's Prescription page the patient asked about, exactly as printed
            fallback += "\n\n" + "\n\n".join(_prescription_page_text(p) for p in pages)
    return fallback, model2, True


def _prescription_page_text(p):
    lines = [f"Prescription page in report {p.get('from_report')} for your {p.get('wound')}:"]
    lines += [f"- {m.get('name')}: {m.get('strength')}, {m.get('dosage')}, {m.get('frequency')}, {m.get('duration')}"
              for m in p.get("medicines") or []]
    lines.append("This page is a demo printed in the report and must not be followed. Only your own doctor can prescribe.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- helpers


def _patient():
    return active_patient()


def _pref():
    p = ChatPreference.query.filter_by(user_id=current_user.id).first()
    return p.language if p else "auto"


def _person_filter(q):
    """Chats of the family member being viewed only (old chats without a person belong to the account holder)."""
    from .family import owner
    p = _patient()
    if p is None:
        return q
    if owner() is not None and owner().id == p.id:
        return q.filter(or_(ChatConversation.patient_id == p.id, ChatConversation.patient_id.is_(None)))
    return q.filter(ChatConversation.patient_id == p.id)


def _own(conv_id):
    c = _person_filter(ChatConversation.query.filter_by(id=conv_id, user_id=current_user.id)).first()
    if c is None:
        abort(404)
    return c


def _conv_json(c):
    return {"id": c.id, "title": c.title, "archived": c.archived, "language": c.language,
            "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at)}


def _msg_json(m):
    return {"id": m.id, "role": m.role, "content": m.content, "language": m.language, "status": m.status,
            "error": m.error, "created_at": _iso(m.created_at), "client_id": m.client_id}


def _error(msg, code):
    return jsonify(error=msg), code


@bp.before_request
@login_required
def _patients_only():
    if current_user.role != "patient":
        return _error("The patient assistant is only available in the patient portal.", 403)


# --------------------------------------------------------------------------- routes


@bp.get("/state")
def state():
    return jsonify(language=_pref(), languages=CHAT_LANGUAGES, ai_enabled=ai.is_configured())


@bp.put("/preferences")
def preferences():
    lang = (request.get_json(silent=True) or {}).get("language")
    if lang not in LANG_CODES:
        return _error("Unknown language.", 400)
    p = ChatPreference.query.filter_by(user_id=current_user.id).first()
    if p is None:
        p = ChatPreference(user_id=current_user.id)
        db.session.add(p)
    p.language = lang
    db.session.commit()
    return jsonify(language=lang)


@bp.get("/conversations")
def conversations():
    q = _person_filter(ChatConversation.query.filter_by(user_id=current_user.id, archived=request.args.get("archived") == "1"))
    term = (request.args.get("q") or "").strip()[:80]
    if term:
        like = f"%{term}%"
        hits = db.session.query(ChatMessage.conversation_id).filter(ChatMessage.content.ilike(like))
        q = q.filter(or_(ChatConversation.title.ilike(like), ChatConversation.id.in_(hits)))
    rows = q.order_by(ChatConversation.updated_at.desc(), ChatConversation.id.desc()).limit(200).all()
    return jsonify(conversations=[_conv_json(c) for c in rows])


@bp.get("/conversations/<int:conv_id>")
def conversation(conv_id):
    c = _own(conv_id)
    q = c.messages
    before = request.args.get("before", type=int)
    if before:
        q = q.filter(ChatMessage.id < before)
    rows = q.order_by(None).order_by(ChatMessage.id.desc()).limit(PAGE + 1).all()
    more = len(rows) > PAGE
    rows = list(reversed(rows[:PAGE]))
    return jsonify(conversation=_conv_json(c), messages=[_msg_json(m) for m in rows], more=more)


@bp.patch("/conversations/<int:conv_id>")
def update_conversation(conv_id):
    c = _own(conv_id)
    data = request.get_json(silent=True) or {}
    if "title" in data:
        title = re.sub(r"\s+", " ", str(data["title"] or "")).strip()[:120]
        if not title:
            return _error("Enter a title.", 400)
        c.title, c.title_auto = title, False
    if "archived" in data:
        c.archived = bool(data["archived"])
    db.session.commit()
    return jsonify(conversation=_conv_json(c))


@bp.delete("/conversations/<int:conv_id>")
def delete_conversation(conv_id):
    c = _own(conv_id)
    db.session.delete(c)
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/messages/<int:msg_id>/speech")
def message_speech(msg_id):
    """Audio of one of the patient's own assistant answers (Listen button). 404 for anyone else's message."""
    from flask import send_file
    from .speech import SpeechError, audio_for
    m = (ChatMessage.query.join(ChatConversation, ChatMessage.conversation_id == ChatConversation.id)
         .filter(ChatMessage.id == msg_id, ChatConversation.user_id == current_user.id, ChatMessage.role == "assistant")
         .first())
    if m is None:
        abort(404)
    lang = request.args.get("lang")
    if lang not in LANG_CODES or lang == "auto":
        lang = m.language if m.language in LANG_CODES and m.language != "auto" else "en"
    try:
        path, mime = audio_for(m.content, lang)
    except SpeechError as e:
        return _error(str(e), 503)
    r = send_file(path, mimetype=mime, conditional=True, max_age=0)
    r.headers["Cache-Control"] = "private, no-store"
    return r


def _answer(conv, user_msg, preference):
    """Ask the AI about one saved user message; saves and returns the assistant message (or raises AIError)."""
    earlier = (conv.messages.filter(ChatMessage.id < user_msg.id, ChatMessage.status.in_(("ok", "answered")))
               .order_by(None).order_by(ChatMessage.id.desc()).limit(HISTORY_TURNS).all())
    history = [{"role": m.role, "content": m.content} for m in reversed(earlier)]
    prev_user = next((h["content"] for h in reversed(history) if h["role"] == "user"), "")
    topics = topics_for(user_msg.content) or topics_for(prev_user)
    lang = target_language(user_msg.content, preference)
    from .settings import WITHHELD_CONTEXT, records_shared_with_ai

    context = (patient_context(_patient(), topics, question=user_msg.content, earlier=prev_user)
               if records_shared_with_ai(current_user) else WITHHELD_CONTEXT)
    today = date.today().isoformat()
    text, model = ai.ask_patient_assistant(context, user_msg.content, history, language=lang, today=today)
    reply_lang = detect_language(text) or (lang if lang != "auto" else "en")
    if mixed_script(text, reply_lang):  # one retry when the model slipped words of another script in
        name = CHAT_LANGUAGES.get(reply_lang, "English")
        text2, model2 = ai.ask_patient_assistant(
            context, user_msg.content, history, language=lang, today=today,
            extra_rule=f" Your previous draft mixed scripts. Write every word in {name} ({name} script only).")
        if not mixed_script(text2, reply_lang):
            text, model = text2, model2
        else:
            current_app.logger.warning("chat reply still mixes scripts (conversation %s)", conv.id)
    claims = overclaims(text, context) if reply_lang == "en" else []
    if claims:  # one retry when the draft claims healing the record does not show
        text2, model2 = ai.ask_patient_assistant(
            context, user_msg.content, history, language=lang, today=today,
            extra_rule=HONESTY_RULE.format(claims="; ".join(f'"{c}"' for c in claims[:3])))
        if overclaims(text2, context):
            current_app.logger.warning("chat reply still overstates healing (conversation %s)", conv.id)
        text, model = text2, model2
    text, model2, _ = safe_reply(
        text, context, user_msg.content,
        lambda rule: ai.ask_patient_assistant(context, user_msg.content, history, language=lang, today=today, extra_rule=rule),
        reply_lang)
    model = model2 or model
    reply = ChatMessage(conversation_id=conv.id, role="assistant", content=text, language=reply_lang, status="ok",
                        model=(model or "")[:80])
    user_msg.status, user_msg.error = "answered", None
    if conv.title_auto and not history:  # first answer: title in the language the conversation is in
        conv.title = auto_title(user_msg.content, reply_lang)
    conv.language = reply_lang
    conv.updated_at = datetime.now()
    db.session.add(reply)
    db.session.commit()
    return reply


def _ask(conv, user_msg, preference):
    try:
        reply = _answer(conv, user_msg, preference)
    except ai.AIError as exc:
        user_msg.status, user_msg.error = "failed", str(exc)[:300]
        db.session.commit()
        return jsonify(error=str(exc), retry=True, conversation=_conv_json(conv), user_message=_msg_json(user_msg)), 502
    except Exception:  # never leave a question stuck as "pending"
        current_app.logger.exception("chat answer failed")
        db.session.rollback()
        user_msg.status, user_msg.error = "failed", "Something went wrong while preparing the answer."
        db.session.commit()
        return jsonify(error=user_msg.error, retry=True, conversation=_conv_json(conv), user_message=_msg_json(user_msg)), 500
    return jsonify(conversation=_conv_json(conv), user_message=_msg_json(user_msg), assistant_message=_msg_json(reply))


@bp.post("/messages")
def send():
    data = request.get_json(silent=True) or {}
    content = (data.get("content") or "").strip()
    if not content:
        return _error("Type or say a question first.", 400)
    if len(content) > 4000:
        return _error("That message is too long (4000 characters at most).", 400)
    client_id = str(data.get("client_id") or "")[:64] or None
    pref = data.get("language") if data.get("language") in LANG_CODES else _pref()

    conv = _own(int(data["conversation_id"])) if data.get("conversation_id") else None
    if client_id:  # same question sent twice (double click, network retry): return what we already have
        dup = (ChatMessage.query.join(ChatConversation)
               .filter(ChatConversation.user_id == current_user.id, ChatMessage.client_id == client_id).first())
        if dup:
            reply = dup.conversation.messages.filter(ChatMessage.id > dup.id, ChatMessage.role == "assistant").first()
            if reply:
                return jsonify(conversation=_conv_json(dup.conversation), user_message=_msg_json(dup),
                               assistant_message=_msg_json(reply), duplicate=True)
            return _error("This message is already being answered.", 409)
    if conv is not None:
        last = conv.messages.order_by(None).order_by(ChatMessage.id.desc()).first()
        if last and last.status == "pending" and datetime.now() - last.created_at < PENDING_TIMEOUT:
            return _error("Please wait for the current answer to finish.", 409)
    if not ai.is_configured():
        return _error("The AI assistant is not set up on this server (no AI key configured).", 503)

    lang = target_language(content, pref)
    if conv is None:
        conv = ChatConversation(user_id=current_user.id, patient_id=getattr(_patient(), "id", None),
                                title=auto_title(content, lang if lang != "auto" else detect_language(content)))
        db.session.add(conv)
        db.session.flush()
    elif conv.title_auto and conv.messages.count() == 0:
        conv.title = auto_title(content, lang)
    if conv.archived:
        conv.archived = False
    msg = ChatMessage(conversation_id=conv.id, role="user", content=content, status="pending", client_id=client_id,
                      language=detect_language(content))
    conv.updated_at = datetime.now()
    db.session.add(msg)
    db.session.commit()
    return _ask(conv, msg, pref)


@bp.post("/conversations/<int:conv_id>/retry")
def retry(conv_id):
    conv = _own(conv_id)
    last = conv.messages.order_by(None).order_by(ChatMessage.id.desc()).first()
    if last is None or last.role != "user" or last.status not in ("failed", "pending"):
        return _error("There is no unanswered question to retry.", 400)
    if last.status == "pending" and datetime.now() - last.created_at < PENDING_TIMEOUT:
        return _error("Please wait for the current answer to finish.", 409)
    if not ai.is_configured():
        return _error("The AI assistant is not set up on this server (no AI key configured).", 503)
    last.status = "pending"
    db.session.commit()
    data = request.get_json(silent=True) or {}
    pref = data.get("language") if data.get("language") in LANG_CODES else _pref()
    return _ask(conv, last, pref)
