"""Geometric measurement and tissue composition of a segmented wound."""
import cv2
import numpy as np

from .segmentation import GRANULATION_MIN_S, skin_pixels

SKIN_RELATIVE_S = 15  # red tissue must be at least this much more saturated (HSV S) than the patient's own skin
SCAB_DARKER_V = 50  # HSV V this far below the skin beside the wound, and not strongly coloured: dark crust or scab
DEEP_RED_DARKER_V = 35  # ... or this much darker (HSV V) while at least as saturated: a deep red wound bed


def _skin_reference(hsv, bgr, mask):
    """Median HSV saturation and value of the skin in a band around the wound; None if too little skin there."""
    d = max(15, int(max(mask.shape[:2]) * 0.05) | 1)
    near = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))) > 0
    gap = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d // 3 | 1, d // 3 | 1))) > 0
    ring = near & ~gap & skin_pixels(bgr)
    if ring.sum() < 200:
        return None
    return float(np.median(hsv[..., 1][ring])), float(np.median(hsv[..., 2][ring]))


def measure(mask, px_per_cm):
    """Area (cm^2), perimeter (cm), length & width (cm, minimum-area bounding box)."""
    area_px = int(np.count_nonzero(mask))
    if area_px == 0 or px_per_cm <= 0:
        return dict(area_cm2=0.0, perimeter_cm=0.0, length_cm=0.0, width_cm=0.0)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    # Light polygon smoothing removes the pixel "staircase" that inflates arc length.
    perim_px = sum(cv2.arcLength(cv2.approxPolyDP(c, 1.0, True), True) for c in contours)
    pts = np.vstack(contours)
    (_, _), (rw, rh), _ = cv2.minAreaRect(pts)
    return dict(
        area_cm2=round(area_px / px_per_cm**2, 3),
        perimeter_cm=round(perim_px / px_per_cm, 3),
        length_cm=round(max(rw, rh) / px_per_cm, 3),
        width_cm=round(min(rw, rh) / px_per_cm, 3),
    )


TISSUE_COLORS_BGR = {
    "granulation": (60, 60, 220),   # red
    "slough": (40, 210, 240),       # yellow
    "necrotic": (40, 40, 40),       # black
    "epithelial": (200, 170, 255),  # pink
}


def tissue_map(bgr, mask):
    """Rule-based HSV tissue classification inside the wound.

    Returns (label image uint8 with 0=outside, 1=granulation, 2=slough, 3=necrotic,
    4=epithelial, and percentages dict). This is a coarse colour heuristic, intended
    for trend tracking, not a histological diagnosis.
    """
    hsv = cv2.cvtColor(cv2.GaussianBlur(bgr, (5, 5), 0), cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0].astype(int), hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    inside = mask > 0
    labels = np.zeros(mask.shape, np.uint8)

    ref = _skin_reference(hsv, cv2.GaussianBlur(bgr, (5, 5), 0), mask)
    necrotic = inside & (v < 70)
    if ref is not None:
        # Dark crust on darker skin is rarely near-black: it is much darker than the skin beside it and only
        # moderately coloured. Without this it would fall through to the pink 'new-skin-like' class.
        necrotic |= inside & (v < ref[1] - SCAB_DARKER_V) & (s < ref[0] + 30)
    slough = inside & ~necrotic & (h >= 14) & (h <= 40) & (s > 60)
    # Red (granulation-like) tissue is clearly more saturated than skin. A fixed limit suits pale skin, but
    # tanned or darker skin under warm light is itself above it, so the limit rises with the patient's own skin
    # beside the wound; otherwise pink new tissue (about as saturated as that skin) would be counted as red.
    red_hue = (h < 14) | (h > 160)
    s_thr = GRANULATION_MIN_S if ref is None else max(GRANULATION_MIN_S, ref[0] + SKIN_RELATIVE_S)
    red = red_hue & (s > s_thr)
    if ref is not None:
        red |= red_hue & (s > max(GRANULATION_MIN_S, ref[0])) & (v < ref[1] - DEEP_RED_DARKER_V)
    granulation = inside & ~necrotic & ~slough & red
    epithelial = inside & ~necrotic & ~slough & ~granulation

    labels[granulation] = 1
    labels[slough] = 2
    labels[necrotic] = 3
    labels[epithelial] = 4
    total = max(1, int(inside.sum()))
    pct = {
        "granulation_pct": round(100 * granulation.sum() / total, 1),
        "slough_pct": round(100 * slough.sum() / total, 1),
        "necrotic_pct": round(100 * necrotic.sum() / total, 1),
        "epithelial_pct": round(100 * epithelial.sum() / total, 1),
    }
    return labels, pct


def render_overlay(bgr, mask, labels, measurements):
    """Tissue-tinted overlay with the wound outline and an area label."""
    out = bgr.copy()
    tint = out.copy()
    for idx, name in enumerate(["granulation", "slough", "necrotic", "epithelial"], start=1):
        tint[labels == idx] = TISSUE_COLORS_BGR[name]
    out = np.where(mask[..., None] > 0, cv2.addWeighted(out, 0.6, tint, 0.4, 0), out)
    thick = max(2, int(round(max(bgr.shape[:2]) / 400)))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(out, contours, -1, (255, 255, 255), thick + 2)
    cv2.drawContours(out, contours, -1, (140, 180, 0), thick)
    return out


def isolate_wound(bgr, mask):
    """Show only the segmented wound in colour; surrounding healthy skin is dimmed to greyscale."""
    gray = cv2.cvtColor(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    dim = (gray.astype(np.float32) * 0.32 + 12).astype(np.uint8)
    out = np.where(mask[..., None] > 0, bgr, dim)
    thick = max(2, int(round(max(bgr.shape[:2]) / 500)))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(out, contours, -1, (166, 220, 20), thick + 2)   # mint halo (BGR)
    cv2.drawContours(out, contours, -1, (255, 255, 255), max(1, thick // 2))
    return out


def crop_to_wound(img, mask, pad=0.9, out_size=360):
    """Square close-up around the wound for thumbnails; whole image if no wound."""
    H, W = mask.shape[:2]
    pts = cv2.findNonZero(mask)
    if pts is None:
        x, y, w, h = 0, 0, W, H
    else:
        x, y, w, h = cv2.boundingRect(pts)
    side = int(max(w, h) * (1 + pad))
    side = max(min(side, max(H, W)), 64)
    cx, cy = x + w // 2, y + h // 2
    x0 = int(np.clip(cx - side // 2, 0, max(0, W - side)))
    y0 = int(np.clip(cy - side // 2, 0, max(0, H - side)))
    crop = img[y0 : y0 + side, x0 : x0 + side]
    return cv2.resize(crop, (out_size, out_size), interpolation=cv2.INTER_AREA)
