"""Longitudinal tracking of one wound across photos: specific failure reasons, alignment with the
previous photo, and the tracking state of a new photo.

States (an observation from image analysis, never a diagnosis):

* ``detected``          a wound outline passed validation in this photo;
* ``healing``           detected, and its calibrated area is clearly smaller than the previous valid
                        calibrated measurement (an observation only - it does not establish healing);
* ``possible-closure``  no identifiable open wound at the previous wound location, in a photo of
                        suitable quality that could be aligned with the previous photo. Always needs
                        clinical confirmation;
* ``inconclusive``      anything else. A failed detection is never treated as healed, and a missing
                        outline is never recorded as 0 cm^2 of wound.
"""
import cv2
import numpy as np

from .segmentation import MIN_CONFIDENCE, MIN_CONFIDENCE_AUTO, REVIEW_METHOD, WOUND_Z, _wound_score, adaptive_skin, body_region

HEALING_DROP = 0.10      # calibrated area at least 10 % below the previous valid one
OPEN_WOUND_FRAC = 0.10   # share of the previous wound area that still looks like wound tissue
UNLIKE_SKIN_FRAC = 0.25  # share of the previous wound area that still looks clearly unlike the skin around it ...
UNLIKE_SKIN_EXCESS = 0.10  # ... and by this much more than that surrounding skin itself does
UNLIKE_L, UNLIKE_C = 25, 12  # 8-bit Lab: lightness or colour this far from the surrounding skin is clearly different
MIN_INLIERS = 20         # feature matches consistent with one camera motion
WORK = 900               # longest side used for alignment


# --------------------------------------------------------------------------- failure reasons
_SEG_REASONS = {
    "no-skin": ("unsuitable", "Unsuitable image",
                "The skin around the wound could not be identified, so there was nothing reliable to measure against.",
                "Photograph the wound with some healthy skin around it, filling most of the frame."),
    "off-skin": ("invalid-mask", "Invalid outline",
                 "The outline that was found ran off the skin onto the background, so it was discarded.",
                 "Use a plain background, or draw a box around the wound on this photo."),
    "too-large": ("invalid-mask", "Invalid outline",
                  "The outline that was found covered most of the visible skin, which is not a plausible wound edge.",
                  "Move closer, or draw a box around the wound on this photo."),
    "cut-off": ("framing", "Wound not fully in frame",
                "The wound appears to reach the edge of the photo, so its full size can't be measured.",
                "If the whole wound is in the photo, draw a snug box around it on this photo; otherwise retake the photo with the whole wound and a margin of healthy skin inside the frame."),
    "low-confidence": ("boundary", "Wound boundary unclear",
                       "No wound edge stood out clearly enough from the surrounding skin.",
                       "Draw a box around the wound on this photo, or retake it in even daylight."),
    "blurry-edge": ("boundary", "Wound boundary blurred",
                    "The edge of the region that was found is too soft to measure reliably.",
                    "Hold the camera steady and tap the wound on screen to focus before taking the photo."),
    "box-tight": ("framing", "Box cuts through the wound",
                  "The box drawn on the photo cuts through the wound.",
                  "Draw the box again with a little healthy skin all round the wound."),
    "mostly-skin": ("invalid-mask", "Outline mostly healthy skin",
                    "Most of the region that was outlined looks like healthy skin rather than wound tissue, so it "
                    "is not a plausible wound edge and was discarded.",
                    "Draw the box closer around the wound, or trace the wound outline yourself on this photo."),
    "box-loose": ("framing", "Box much larger than the wound",
                  "Only a small part of the box you drew stood out as wound, so it is unclear which part is the wound.",
                  "Draw the box closer around the wound, with only a thin margin of skin."),
    "none-in-box": ("boundary", "No wound edge found inside the box",
                    "No region inside the box you drew stood out from the surrounding skin, so no outline was found "
                    "and nothing could be measured.",
                    "Check the box covers the wound, or trace the wound outline yourself on this photo."),
    "edge-unclear": ("boundary", "Wound edge uncertain",
                     "Part of the wound was found inside your box, but its outer edge merges into neighbouring "
                     "tissue or shadow, so the full wound boundary could not be confirmed automatically.",
                     "Trace the wound outline yourself on this photo, or retake it in even daylight without shadow "
                     "across the wound."),
    "box-dependent": ("boundary", "Outline not consistent",
                      "The outline changed substantially when the box was drawn slightly differently, so the wound "
                      "edge found is not reliable enough to measure.",
                      "Trace the wound outline yourself on this photo, or retake it in even daylight."),
}
# Minimum separation the outline must reach, as validated in segmentation (box drawn / automatic).
_SEPARATION_MIN = {True: MIN_CONFIDENCE, False: MIN_CONFIDENCE_AUTO}
_QUALITY_REASONS = {
    "clarity": ("blur", "Photo blurred"),
    "lighting": ("lighting", "Lighting"),
    "resolution": ("resolution", "Low resolution"),
    "visibility": ("framing", "Framing"),
}


def review_reason(method):
    """The segmentation's rejection key (e.g. 'low-confidence'), or None for an accepted outline."""
    if not method or not method.startswith(REVIEW_METHOD):
        return None
    return method.partition(":")[2] or "low-confidence"


def failure_reasons(method, confidence=None, quality=None, boxed=False):
    """Specific, plain-language reasons why no measurement was taken.

    Combines the stored image-quality checks (blur, lighting, resolution, framing) with the reason the
    outline was rejected. Returns a list of {key, title, detail, action}.
    """
    out, seen = [], set()
    for c in (quality or {}).get("checks", []):
        if c.get("status") in ("poor", "warn") and c.get("key") in _QUALITY_REASONS:
            key, title = _QUALITY_REASONS[c["key"]]
            if (key, c.get("value")) in seen:
                continue
            seen.add((key, c.get("value")))
            out.append(dict(key=key, title=f"{title}: {c.get('value', '')}".rstrip(": "), detail=c.get("message", ""),
                            action=None, severity=c["status"]))
    reason = review_reason(method)
    if reason:
        key, title, detail, action = _SEG_REASONS.get(reason, _SEG_REASONS["low-confidence"])
        # Only quote a separation that was actually measured on an outline (0 means none was found),
        # against the threshold that was really applied to this run.
        if reason == "low-confidence" and confidence:
            detail += (f" Separation from the surrounding skin was {confidence:.0%}; at least "
                       f"{_SEPARATION_MIN[bool(boxed)]:.0%} is required.")
        out.append(dict(key=key, title=title, detail=detail, action=action, severity="poor"))
    return out


# --------------------------------------------------------------------------- alignment
def _gray(bgr):
    s = min(1.0, WORK / max(bgr.shape[:2]))
    small = cv2.resize(bgr, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else bgr
    g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(g), s


def register(prev_bgr, cur_bgr):
    """Align the previous photo to the current one with ORB features and a RANSAC homography.

    Returns (info, H) where H maps previous-photo pixels to current-photo pixels (full resolution),
    or None when the photos could not be aligned reliably. ``info`` is JSON-safe.
    """
    g1, s1 = _gray(prev_bgr)
    g2, s2 = _gray(cur_bgr)
    orb = cv2.ORB_create(nfeatures=3000, fastThreshold=10)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    info = dict(ok=False, matches=0, inliers=0, scale=None, rotation_deg=None)
    if d1 is None or d2 is None or len(k1) < MIN_INLIERS or len(k2) < MIN_INLIERS:
        info["note"] = "Too few distinctive features to align this photo with the previous one."
        return info, None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [m for m, *rest in (p for p in pairs if p) if not rest or m.distance < 0.75 * rest[0].distance]
    info["matches"] = len(good)
    if len(good) < MIN_INLIERS:
        info["note"] = "The photo shares too few features with the previous one to be aligned."
        return info, None
    src = np.float32([k1[m.queryIdx].pt for m in good]) / s1
    dst = np.float32([k2[m.trainIdx].pt for m in good]) / s2
    cv2.setRNGSeed(20261)  # RANSAC samples randomly: seed it so the same pair always gives the same answer
    H, inl = cv2.findHomography(src, dst, cv2.RANSAC, 4.0 / s2)
    n_in = int(inl.sum()) if inl is not None else 0
    info["inliers"] = n_in
    if H is None or n_in < MIN_INLIERS or n_in < 0.25 * len(good):
        info["note"] = "The photo could not be aligned reliably with the previous one."
        return info, None
    a = H[:2, :2] / H[2, 2]
    det = float(np.linalg.det(a))
    persp = float(np.abs(H[2, :2] / H[2, 2]).max())
    if det <= 0 or persp > 0.002:
        info["note"] = "The alignment with the previous photo was implausible (strong perspective change)."
        return info, None
    scale = float(np.sqrt(det))
    if not 0.5 <= scale <= 2.0:
        info["note"] = "The camera distance differs too much from the previous photo to compare the same area."
        return info, None
    info.update(ok=True, scale=round(scale, 3), rotation_deg=round(float(np.degrees(np.arctan2(a[1, 0], a[0, 0]))), 1),
                note="Aligned with the previous photo.")
    return info, H


def location_check(cur_bgr, prev_mask, H):
    """Look at the previous wound location in the current photo.

    Returns {visible, wound_like} where ``wound_like`` is the share of the previous wound area that is
    clearly wound-like against the patient's own skin around it (same evidence the segmenter uses).
    """
    h, w = cur_bgr.shape[:2]
    warped = cv2.warpPerspective(prev_mask, H, (w, h), flags=cv2.INTER_NEAREST)
    inside = np.count_nonzero(warped)  # the part of the previous wound that falls inside this photo
    expected = np.count_nonzero(prev_mask) * abs(np.linalg.det(H[:2, :2] / H[2, 2]))
    if inside == 0 or inside < 0.9 * expected:
        return dict(visible=False, wound_like=None)
    s = min(1.0, 768 / max(h, w))
    small = cv2.resize(cur_bgr, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else cur_bgr
    wm = cv2.resize(warped, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    lab = cv2.cvtColor(blur, cv2.COLOR_BGR2LAB)
    body = body_region(small) > 0
    skin = adaptive_skin(blur) & body
    if body[wm].mean() < 0.8:
        return dict(visible=False, wound_like=None)  # the location is not on the skin in this photo
    d = max(9, int(round(min(small.shape[:2]) * 0.08)) | 1)
    ring = (cv2.dilate(wm.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))) > 0) & ~wm & skin
    sample = ring if ring.sum() >= 200 else skin
    if sample.sum() < 50:
        return dict(visible=False, wound_like=None)
    score = _wound_score(lab, sample)
    # Independent of the wound-colour score: closed skin looks like the skin around it. A dark crust on dark skin
    # or a pale healing rim can score low as 'wound-like' and still be plainly unlike the surrounding skin.
    labf = lab.astype(np.float32)
    med = np.median(labf[sample], axis=0)
    unlike = ((np.abs(labf[..., 0] - med[0]) >= UNLIKE_L)
              | (np.hypot(labf[..., 1] - med[1], labf[..., 2] - med[2]) >= UNLIKE_C))
    return dict(visible=True, wound_like=round(float((score[wm] >= WOUND_Z).mean()), 3),
                unlike_skin=round(float(unlike[wm].mean()), 3), unlike_ring=round(float(unlike[sample].mean()), 3))


# --------------------------------------------------------------------------- state
def assess_photo(cur_bgr, method, area_cm2, calibrated, quality, previous=None):
    """Tracking state for one photo.

    ``previous``: the most recent earlier photo of the same wound with a validated outline, as a dict
    {bgr, mask, area_cm2, calibrated}; ``previous_valid_area`` (calibrated cm^2 or None) may be included
    for the healing comparison. Returns {state, reasons, notes, registration, closure_status}.
    """
    reasons, notes = [], []
    registration, H = None, None
    if previous is not None:
        registration, H = register(previous["bgr"], cur_bgr)
        if not registration["ok"]:
            notes.append(registration["note"] + " Differences in angle, distance or lighting may affect any comparison.")
        elif registration["scale"] and abs(registration["scale"] - 1) > 0.15:
            notes.append(f"The camera was about {abs(registration['scale'] - 1):.0%} "
                         f"{'closer' if registration['scale'] > 1 else 'further away'} than in the previous photo; "
                         "only calibrated measurements are comparable.")

    detected = review_reason(method) is None and (area_cm2 or 0) > 0
    if detected:
        state = "detected"
        prev_area = (previous or {}).get("valid_area")
        if calibrated and prev_area:
            if area_cm2 <= prev_area * (1 - HEALING_DROP):
                state = "healing"
                notes.append(f"Measured area is {1 - area_cm2 / prev_area:.0%} smaller than the previous calibrated "
                             "measurement. This is an observation from the photos, not a clinical assessment.")
        elif previous is not None:
            notes.append("Size can't be compared with earlier photos unless both are calibrated with a ruler.")
        return dict(state=state, reasons=[], notes=notes, registration=registration, closure_status=None)

    # No validated outline. Never treated as healed; possible closure needs every condition below.
    reasons = failure_reasons(method, None, quality)
    seg = review_reason(method) or "low-confidence"
    blocked = []
    if quality is None or quality.get("overall") == "poor":
        blocked.append("the photo quality is not good enough to rule out a wound")
    if seg != "low-confidence":
        blocked.append("the photo is not suitable for judging whether the wound has closed")
    if previous is None:
        blocked.append("there is no earlier photo of this wound with a detected outline to compare with")
    elif H is None:
        blocked.append("the previous wound location could not be matched in this photo")
    else:  # aligned: always look at the previous location, whatever else blocks a closure suggestion
        loc = location_check(cur_bgr, previous["mask"], H)
        registration["location"] = loc
        if not loc["visible"]:
            blocked.append("the previous wound location is not fully visible on the skin in this photo")
        elif loc["wound_like"] >= OPEN_WOUND_FRAC:
            blocked.append(f"wound-like tissue is still visible at the previous wound location "
                           f"({loc['wound_like']:.0%} of its area), although its edge could not be outlined")
        elif (loc.get("unlike_skin", 1.0) >= UNLIKE_SKIN_FRAC
              and loc["unlike_skin"] >= loc.get("unlike_ring", 0.0) + UNLIKE_SKIN_EXCESS):
            blocked.append(f"the previous wound location still looks clearly different from the skin around it "
                           f"({loc['unlike_skin']:.0%} of its area), so the wound may still be open")
    if blocked:
        notes.append("Closure was not considered because " + "; ".join(blocked) + ".")
        return dict(state="inconclusive", reasons=reasons, notes=notes, registration=registration, closure_status=None)
    notes.append("No identifiable open wound was found at the previous wound location "
                 f"({registration['location']['wound_like']:.0%} wound-like tissue). "
                 "This may indicate wound closure, but it requires clinical confirmation.")
    return dict(state="possible-closure", reasons=[], notes=notes, registration=registration,
                closure_status="ai-suggested")
