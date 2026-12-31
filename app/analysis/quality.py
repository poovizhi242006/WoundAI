"""Smart photo quality checks run before a wound photo is analysed.

Each check is a small function returning a check dict:
    {"key", "label", "status", "value", "message", "metric"}
with status one of "good", "warn", "poor" or "pending" (not verified).

The checks are independent so they can be reused, tuned or replaced later (for example
the wound-visibility check can be pointed at a trained segmentation model).

Thresholds were calibrated on real wound photos and on synthetic test images with
known amounts of Gaussian/motion blur, darkening and over-exposure (tests/test_quality.py).
"""
import cv2
import numpy as np

# --- thresholds ------------------------------------------------------------
BLUR_GOOD, BLUR_POOR = 0.40, 0.52          # Crete blur score: 0 = sharp, 1 = fully blurred
DARK_POOR, DARK_WARN = 55, 85               # mean luminance (0-255)
BRIGHT_WARN, BRIGHT_POOR = 205, 228
CLIP_WARN, CLIP_POOR = 0.10, 0.25           # share of blown-out (>=250) pixels
SHADOW_WARN, SHADOW_POOR = 0.25, 0.45       # share of near-black (<=20) pixels
FLAT_STD = 16                               # luminance std below this = very flat/hazy light
RES_POOR, RES_WARN = 480, 720               # shortest side in pixels
WOUND_TINY, WOUND_HUGE = 0.003, 0.60        # wound area as a share of the frame
ANALYSIS_SIDE = 1000                        # images are resized to this long side for the checks


def _check(key, label, status, value, message, **metric):
    return {"key": key, "label": label, "status": status, "value": value, "message": message,
            "metric": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in metric.items()}}


def _working_gray(bgr):
    h, w = bgr.shape[:2]
    s = min(1.0, ANALYSIS_SIDE / max(h, w))
    small = cv2.resize(bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else bgr
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)


def blur_score(gray):
    """No-reference perceptual blur metric (Crete et al., 2007).

    Re-blurs the image and measures how much neighbouring-pixel variation is lost. A sharp
    image loses a lot (score near 0), an already blurred one loses little (score near 1).
    Independent of brightness and contrast; the worse of the horizontal/vertical directions
    is used so motion blur in one direction is caught.
    """
    g = gray.astype(np.float64)
    scores = []
    for axis, ksize in ((0, (1, 9)), (1, (9, 1))):  # (width, height) of the averaging kernel
        b = cv2.blur(g, ksize)
        d_f = np.abs(np.diff(g, axis=axis))
        d_b = np.abs(np.diff(b, axis=axis))
        s_f = d_f.sum()
        if s_f <= 0:
            return 1.0
        scores.append((s_f - np.maximum(0, d_f - d_b).sum()) / s_f)
    return float(max(scores))


def check_clarity(gray):
    score = blur_score(gray)
    if score <= BLUR_GOOD:
        return _check("clarity", "Image clarity", "good", "Sharp", "The photo is in focus.", blur=score)
    if score <= BLUR_POOR:
        return _check("clarity", "Image clarity", "warn", "Slightly blurry",
                      "The photo looks slightly soft. Hold the camera steady and tap the wound to focus.", blur=score)
    return _check("clarity", "Image clarity", "poor", "Blurry",
                  "The photo appears blurry. Please keep your camera steady and tap the wound to focus before taking it.",
                  blur=score)


def check_lighting(gray):
    mean = float(gray.mean())
    std = float(gray.std())
    clipped = float((gray >= 250).mean())
    shadow = float((gray <= 20).mean())
    m = dict(mean=mean, std=std, clipped=clipped, shadow=shadow)
    if mean < DARK_POOR or shadow > SHADOW_POOR:
        return _check("lighting", "Lighting", "poor", "Too dark",
                      "The image appears too dark. Try taking the photograph in better lighting, such as near a window.", **m)
    if mean > BRIGHT_POOR or clipped > CLIP_POOR:
        return _check("lighting", "Lighting", "poor", "Overexposed",
                      "The image is overexposed. Turn off the flash and avoid direct, bright light on the wound.", **m)
    if mean < DARK_WARN or shadow > SHADOW_WARN:
        return _check("lighting", "Lighting", "warn", "A little dark",
                      "The lighting is a little dim. More even light will make the colours more accurate.", **m)
    if mean > BRIGHT_WARN or clipped > CLIP_WARN:
        return _check("lighting", "Lighting", "warn", "Very bright",
                      "Parts of the photo are very bright. Avoid flash and shiny reflections on the wound.", **m)
    if std < FLAT_STD:
        return _check("lighting", "Lighting", "warn", "Low contrast",
                      "The photo looks flat or hazy. Wipe the camera lens and use even daylight.", **m)
    return _check("lighting", "Lighting", "good", "Well lit", "The lighting is even.", **m)


def check_resolution(width, height):
    short = min(width, height)
    value = f"{width} × {height} px"
    m = dict(width=width, height=height, megapixels=width * height / 1e6)
    if short < RES_POOR:
        return _check("resolution", "Image resolution", "poor", value,
                      f"The image is too small for reliable measurement (under {RES_POOR} px). Use your camera's normal photo mode.", **m)
    if short < RES_WARN:
        return _check("resolution", "Image resolution", "warn", value,
                      "The resolution is low. A larger photo gives more precise measurements.", **m)
    return _check("resolution", "Image resolution", "good", value, "The resolution is sufficient.", **m)


def check_visibility(bgr, detector=None):
    """Wound visibility. Returns "pending" unless a validated wound detector is supplied.

    ``detector(bgr) -> (mask, confidence)`` must return a binary wound mask and a 0-1
    confidence. The app's classical OpenCV segmentation is NOT used here: run without a
    user-drawn box on real photos it can outline the whole limb instead of the wound
    (checked on a real heel-ulcer photo), so a verdict from it would be unreliable.
    Plug in a validated model (e.g. trained U-Net weights) to enable this check.
    """
    label = "Wound visibility"
    if detector is None:
        return _check("visibility", label, "pending", "Pending",
                      "Wound visibility is confirmed when you box the wound and during analysis. "
                      "Keep the entire wound in the frame with some healthy skin around it.", preliminary=True)
    try:
        mask, conf = detector(bgr)
    except Exception:  # noqa: BLE001 - a failed preview must never block the upload
        mask, conf = None, 0.0
    if mask is None or not mask.any() or conf < 0.5:
        return _check("visibility", label, "pending", "Not confirmed",
                      "We couldn't confirm the wound automatically. Draw a box around it in the next step.",
                      preliminary=True, confidence=float(conf or 0))
    frac = float((mask > 0).mean())
    edge = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]])
    touches_edge = float((edge > 0).mean()) > 0.02
    m = dict(preliminary=True, confidence=float(conf), area_fraction=frac, touches_edge=touches_edge)
    if frac < WOUND_TINY:
        return _check("visibility", label, "warn", "Wound looks small",
                      "Move closer to the wound while keeping the entire wound visible.", **m)
    if frac > WOUND_HUGE:
        return _check("visibility", label, "warn", "Too close",
                      "Step back a little so some healthy skin is visible around the wound.", **m)
    if touches_edge:
        return _check("visibility", label, "warn", "May be cut off",
                      "The wound seems to reach the edge of the photo. Keep the entire wound inside the frame.", **m)
    return _check("visibility", label, "good", "Wound visible", "The wound is clearly visible in the frame.", **m)


def assess(bgr, detector=None):
    """Run every check and combine them into an overall verdict.

    ``detector`` is an optional validated wound detector for the visibility check.
    """
    h, w = bgr.shape[:2]
    gray = _working_gray(bgr)
    checks = [check_clarity(gray), check_lighting(gray), check_resolution(w, h), check_visibility(bgr, detector)]
    required = [c for c in checks if c["key"] in ("clarity", "lighting", "resolution")]
    if any(c["status"] == "poor" for c in required):
        overall, title = "poor", "Retake recommended"
    elif any(c["status"] == "warn" for c in checks):
        overall, title = "warn", "Usable, could be better"
    else:
        overall, title = "good", "Ready for analysis"
    tips = [c["message"] for c in checks if c["status"] in ("poor", "warn")]
    if not tips:
        tips = ["Your image is clear and ready for further processing."]
    notes = [c["message"] for c in checks if c["status"] == "pending"]  # not verified yet: shown as info
    return {"overall": overall, "title": title, "ready": overall != "poor",
            "width": w, "height": h, "checks": checks, "recommendations": tips, "notes": notes}
