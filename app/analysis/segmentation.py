"""Wound segmentation.

Two back-ends:
  * U-Net (PyTorch) - used automatically when trained weights exist and torch is installed.
  * Classical OpenCV pipeline - colour-distance scoring against the patient's own skin, Otsu
    thresholding, centre-weighted component selection and GrabCut refinement. If the
    clinician draws a box around the wound, GrabCut is seeded with that box.

Both back-ends first find the patient's body region (skin plus the wound tissue lying on it),
search for the wound only inside it, and clip the final outline to it, so dark backgrounds,
floors, clothing and nearby objects can never become "wound". Every outline is then validated
(see ``validate``); an outline that fails is not measured: the scan is returned empty with
method ``needs-review:<reason>`` so the user is asked to correct it by drawing a box.
"""
import logging
import os

import cv2
import numpy as np

log = logging.getLogger(__name__)
RNG_SEED = 20261  # OpenCV random steps (k-means, GrabCut) are seeded so an analysis is repeatable
WORK_SIZE = 768  # longest side used for the classical pipeline
RESAMPLE_MIN_OVERLAP = 0.5  # share of the re-scored seed that must lie in the first candidate's neighbourhood
WOUND_Z = 2.5  # robust z-score above the patient's own skin that counts as clearly wound-like
CRUST_DARKER_L = 50  # 8-bit Lab L (about 20 L*) darker than the skin reference: crust, not epithelium
GRANULATION_MIN_S = 120  # HSV saturation; normal skin tones sit around 60-110
REVIEW_METHOD = "needs-review"  # stored in Scan.method when the outline was rejected

# Skin in YCrCb. Cr/Cb (chroma) separate skin from black, grey, white and blue/green surfaces across
# light-to-very-dark skin tones; the luma floor drops near-black background and deep shadow.
SKIN_Y_MIN, SKIN_CR, SKIN_CB = 32, (133, 182), (70, 135)
BODY_MIN_FRAC = 0.04     # less skin than this in the frame -> we cannot tell where the patient is
MAX_WOUND_OF_BODY = 0.55  # an outline covering most of the skin is the limb, not the wound
MAX_LEAK = 0.20          # share of the raw outline lying off the skin before clipping
MAX_EDGE_TOUCH = 0.08    # share of the outline running along the photo edge (wound cut off)
MIN_CONFIDENCE = 0.15       # with a box drawn by the user
MIN_CONFIDENCE_AUTO = 0.5   # without one the edge must be clearly separable from the skin
MIN_OF_BOX = 0.05          # a drawn box should be largely wound, not a speck inside it
MAX_ON_BOX = 0.2           # outline running along the drawn box: the box cuts through the wound
MIN_SKIN_AROUND = 0.9       # share of the band just outside the outline that lies on the body
MIN_EDGE_SHARPNESS = 0.9   # colour gradient across the outline / colour step; blurred edges fall well below
REVIEW_REASONS = {
    "no-skin": "The patient's skin could not be identified in the photo.",
    "off-skin": "The detected outline runs off the skin onto the background.",
    "too-large": "The detected outline covers most of the visible skin, so the wound edge is unclear.",
    "cut-off": "The wound appears to reach the edge of the photo.",
    "low-confidence": "The wound edge could not be identified confidently.",
    "blurry-edge": "The wound edge is too blurred to measure reliably.",
    "box-tight": "The box cuts through the wound. Draw it with a little healthy skin all round.",
    "none-in-box": "No wound outline could be separated from the skin inside the box that was drawn.",
    "edge-unclear": "Part of the wound was found, but its outer edge merges into neighbouring tissue or shadow, "
                    "so the full wound boundary is uncertain.",
    "mostly-skin": "Most of the outlined region looks like healthy skin rather than wound tissue, so the outline "
                   "is not a plausible wound edge.",
    "box-loose": "The box is much larger than the wound region that was found, so it is unclear which part "
                 "of the box is the wound.",
    "box-dependent": "The outline changed substantially when the box was drawn slightly differently, so the "
                     "wound edge is not reliable.",
}
SOFT_EDGE_TIGHTEN = True        # try the wound bed when an outline is refused only for a soft edge
TIGHTEN_Z = (WOUND_Z, 3.5, 5.0, 7.0)  # increasingly strict "clearly wound-like" levels tried in turn
TIGHTEN_MIN_KEEP = 0.2          # the tightened outline must keep at least this share: no specks
TIGHTEN_CRISP = 1.2             # edge sharpness clearly above MIN_EDGE_SHARPNESS: the outline sits on a crisp edge
TIGHTEN_MIN_FIRST = 0.6         # only a mildly soft first outline is tightened; a blurred photo scores far lower
MIN_WOUND_COVERAGE = 0.5  # share of an outline that must be clearly wound-like against the patient's own skin
NEAR_BLACK_L = 40  # 8-bit Lab L: below this a pixel is treated as background/deep shadow, never wound or skin


class WoundSegmenter:
    def __init__(self, weights_path=None):
        self.unet = None
        if weights_path and os.path.exists(weights_path):
            try:
                from ml.predict import UNetPredictor

                self.unet = UNetPredictor(weights_path)
                log.info("U-Net weights loaded from %s", weights_path)
            except Exception as exc:  # torch missing or bad weights -> classical fallback
                log.warning("U-Net unavailable (%s); using OpenCV segmentation", exc)

    @property
    def backend(self):
        return "U-Net" if self.unet else "OpenCV (classical)"

    def segment(self, bgr, roi=None):
        """Return (mask uint8 {0,255} at full resolution, method name, confidence 0-1).

        A rejected outline comes back as an empty mask with method ``needs-review:<reason>``.
        """
        return self.segment_detailed(bgr, roi)[:3]

    def segment_detailed(self, bgr, roi=None):
        """Like ``segment`` plus the review reason key (None when the outline was accepted)."""
        if self.unet is not None:
            raw, conf = self.unet.predict(bgr)
            if roi:
                raw = _restrict_to_roi(raw, roi)
            body = body_region(bgr, _box_centre(roi) if roi else None)
            mask = clean_mask(np.where(body > 0, raw, 0).astype(np.uint8))
            if mask.any():
                reason = validate(raw, mask, body, conf, roi, bgr)
                if reason is None:
                    return mask, "unet", conf, None
                log.info("U-Net outline rejected (%s); trying OpenCV", reason)
            else:
                log.info("U-Net found no wound on the skin; falling back to OpenCV")
        return classical_segment(bgr, roi, detailed=True)


# --------------------------------------------------------------------------- body region


def review_message(method):
    """Plain-language reason for a rejected outline, from the stored Scan.method; None if accepted."""
    if not method or not method.startswith(REVIEW_METHOD):
        return None
    key = method.partition(":")[2]
    return REVIEW_REASONS.get(key, REVIEW_REASONS["low-confidence"])


def skin_pixels(bgr):
    """Boolean map of skin-coloured pixels (any skin tone); excludes black, grey, white, deep shadow."""
    ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    return ((y >= SKIN_Y_MIN) & (cr >= SKIN_CR[0]) & (cr <= SKIN_CR[1])
            & (cb >= SKIN_CB[0]) & (cb <= SKIN_CB[1]))


def adaptive_skin(bgr):
    """Skin map that also works under strongly coloured lighting.

    The fixed YCrCb rule (skin_pixels) assumes warm or neutral light. Under cool light pale skin turns
    neutral or bluish-grey and fails it entirely, while a brown table passes. When the fixed rule finds
    little skin among the bright pixels in the middle of the photo (where people put the wound), this
    photo's own skin colour is learnt instead: the dominant bright, low-saturation colour cluster in the
    centre. Pixels close to that colour are added. Saturated objects (blue paper, red cloth, dark wood,
    black keyboards) differ in colour or brightness and stay out.
    """
    fixed = skin_pixels(bgr)
    h, w = bgr.shape[:2]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    cy0, cy1, cx0, cx1 = int(h * 0.25), int(h * 0.75), int(w * 0.25), int(w * 0.75)
    win = lab[cy0:cy1, cx0:cx1].reshape(-1, 3)
    bright = win[win[:, 0] >= 90]
    if len(bright) < 500 or fixed[cy0:cy1, cx0:cx1].reshape(-1)[win[:, 0] >= 90].mean() >= 0.5:
        return fixed
    rng = np.random.default_rng(0)
    pts = bright[rng.choice(len(bright), min(len(bright), 6000), replace=False)]
    cv2.setRNGSeed(RNG_SEED)  # same photo -> same result, every time
    _, lbl, centers = cv2.kmeans(pts, 3, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5),
                                 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(lbl.ravel(), minlength=3)
    chroma = np.hypot(centers[:, 1] - 128, centers[:, 2] - 128)
    ok = [i for i in range(3) if chroma[i] < 16 and counts[i] >= 0.25 * len(pts)]
    if not ok:
        return fixed
    c = centers[max(ok, key=lambda i: counts[i])]
    learnt = ((np.abs(lab[..., 0] - c[0]) < 50) & (np.abs(lab[..., 1] - c[1]) < 7) & (np.abs(lab[..., 2] - c[2]) < 7)
              & (lab[..., 0] >= 60))
    return fixed | learnt


def _wound_tissue_pixels(bgr):
    """Red granulation and yellow slough: colours a wound bed has but skin, in general, does not."""
    ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    y, cr, cb = ycc[..., 0].astype(int), ycc[..., 1].astype(int), ycc[..., 2].astype(int)
    red = (cr > SKIN_CR[1] - 12) & (y >= 25)
    yellow = (cb < SKIN_CB[0] + 15) & (cr >= 128) & (y >= 80)
    return red | yellow


def _wound_core(dist, mask, h, w, z=WOUND_Z):
    """The clearly wound-like part (robust z >= z) of an outline that took in too much skin: its main
    component, with small gaps bridged and holes filled. None if too little of the outline is clearly wound-like."""
    clear = ((dist >= z) & (mask > 0)).astype(np.uint8) * 255
    clear = cv2.morphologyEx(clear, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    if np.count_nonzero(clear) < max(0.002 * h * w, 0.12 * np.count_nonzero(mask)):
        return None
    k = max(5, int(round(min(h, w) * 0.02)) | 1)
    clear = cv2.morphologyEx(clear, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    core = _pick_component(clear)
    if not core.any():
        return None
    core = _fill_holes(core) & np.where(mask > 0, 255, 0).astype(np.uint8)
    return clean_mask(core) if np.count_nonzero(core) >= 0.002 * h * w else None


LOCAL_MIN_MEDIAN = 1.25  # robust z against the skin right around the outline: a healing wound's typical pixel
LOCAL_MIN_RATIO = 4.0    # ... and this many times more wound-like than that surrounding skin itself
LOCAL_MIN_SHARE = 0.8    # share of the outline at least mildly wound-like (z >= 1) against that skin


def _stands_out_locally(lab, mask, skin, h, w):
    """True when an outline is consistently and clearly different from the healthy skin directly around it.

    The patient-wide skin reference spreads with lighting across the limb, so a pale healing wound can fall
    below WOUND_Z against it. Measured against the ring of skin just outside the outline, a real wound stands
    out as a whole (most pixels, a high median, far above the ring's own level); a sweep of ordinary skin does not."""
    d = max(9, int(round(min(h, w) * 0.07)) | 1)
    near = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d)))
    gap = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d // 3 | 1, d // 3 | 1)))
    ring = skin & (near > 0) & (gap == 0)
    if ring.sum() < 300 or not mask.any():
        return False
    local = _wound_score(lab, ring)
    inside = local[mask > 0]
    med_in, med_ring = float(np.median(inside)), float(np.median(local[ring]))
    return (med_in >= LOCAL_MIN_MEDIAN and med_in >= LOCAL_MIN_RATIO * max(med_ring, 0.05)
            and float(np.mean(inside >= 1.0)) >= LOCAL_MIN_SHARE)


DARK_MIN_DL = 25          # 8-bit Lab L: this much darker than the local skin counts as clearly darker
DARK_MIN_MEDIAN_DL = 20   # the outline as a whole must be at least this much darker than the skin around it
DARK_MIN_AREA = 0.003     # of the working image: smaller dark specks are pores, hair or freckles
DARK_MAX_CIRCLE_FILL = 0.9  # a near-perfect dark disc is a mole or a sticker, not a wound


def _dark_region_segment(small, blur, body):
    """Second detection path for wounds that differ from the skin mainly by being darker (dark crust or eschar,
    a deep or dark wound bed), common on darker skin where the colour score sees little difference.

    Each pixel is compared with the median lightness of the skin around it (a large local window), so lighting
    gradients and overall skin tone cancel out. The clearly darker region near the centre seeds GrabCut.
    Returns (mask, confidence, local darkness map) or (None, 0, None)."""
    h, w = small.shape[:2]
    lab = cv2.cvtColor(blur, cv2.COLOR_BGR2LAB).astype(np.float32)
    inner = cv2.erode(body.astype(np.uint8), np.ones((15, 15), np.uint8)) > 0  # not the body's own edge
    if inner.sum() < 1000:
        return None, 0.0, None
    L = lab[..., 0].copy()
    L[~body] = np.median(L[body])
    k = min(int(min(h, w) * 0.35) | 1, 255)
    local = cv2.medianBlur(np.clip(L, 0, 255).astype(np.uint8), k).astype(np.float32)
    dl = local - lab[..., 0]
    dl[~inner] = 0
    strong = ((dl >= DARK_MIN_DL) & inner).astype(np.uint8) * 255
    g = max(5, int(min(h, w) * 0.02) | 1)
    strong = cv2.morphologyEx(strong, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))  # creases and hair are thin
    strong = cv2.morphologyEx(strong, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (g, g)))
    seed = _pick_component(strong)
    if np.count_nonzero(seed) < DARK_MIN_AREA * h * w:
        return None, 0.0, None
    seed = _fill_holes(seed)
    gc = np.full((h, w), cv2.GC_BGD, np.uint8)
    gc[cv2.dilate(seed, np.ones((15, 15), np.uint8), iterations=2) > 0] = cv2.GC_PR_BGD
    gc[seed > 0] = cv2.GC_PR_FGD
    gc[cv2.erode(seed, np.ones((5, 5), np.uint8), iterations=2) > 0] = cv2.GC_FGD
    gc[~body] = cv2.GC_BGD
    try:
        cv2.setRNGSeed(RNG_SEED)  # GrabCut seeds its colour models randomly: fix it
        cv2.grabCut(small, gc, None, np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_MASK)
        m = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    except cv2.error:
        m = seed
    m = clean_mask(np.where(body, m, 0).astype(np.uint8))
    if np.count_nonzero(m) < DARK_MIN_AREA * h * w or np.median(dl[m > 0]) < DARK_MIN_MEDIAN_DL:
        return None, 0.0, None
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    (_, _), rad = cv2.minEnclosingCircle(np.vstack(cnts))
    if np.count_nonzero(m) / max(1.0, np.pi * rad * rad) > DARK_MAX_CIRCLE_FILL:
        return None, 0.0, None
    ring = (cv2.dilate(m, np.ones((15, 15), np.uint8), iterations=2) > 0) & (m == 0) & body
    inside = float(dl[m > 0].mean())
    outside = float(dl[ring].mean()) if ring.any() else 0.0
    conf = float(np.clip((inside - max(outside, 0.0)) / (inside + 1e-6), 0, 1))
    return m, conf, dl


def _fill_holes(m):
    out = np.zeros_like(m)
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(out, contours, -1, 255, thickness=cv2.FILLED)
    return out


def _colour_body(skin, cand, k, h, w):
    """Fallback body region: every large component that is mostly skin-coloured."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(cand, 8)
    keep = np.zeros((h, w), np.uint8)
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 0.015 * h * w:
            continue
        comp = labels == i
        if skin[comp].sum() < 0.35 * area:  # mostly non-skin colour: an object, not the patient
            continue
        keep[comp] = 255
    return keep


def body_region(bgr, anchor=None):
    """uint8 {0,255} mask of the patient's body surface: skin, plus wound tissue on it, holes filled.

    1. Colour: skin-coloured pixels (any skin tone) plus red/yellow wound-bed colours.
    2. Boundaries: the colour map is cut along strong image edges, so a skin-coloured floor, wooden
       bench or wall touching the limb becomes a separate region.
    3. Location: only regions under the anchor (the centre of the drawn box, else of the photo, which
       is where people centre the wound) are kept. Enclosed holes such as dark necrotic tissue are filled.
    Background, floors, clothing and objects stay outside. If too little skin lies under the anchor,
    it falls back to all large, mostly skin-coloured regions.
    """
    h, w = bgr.shape[:2]
    small = cv2.GaussianBlur(bgr, (5, 5), 0)
    skin = adaptive_skin(small)
    cand = (skin | _wound_tissue_pixels(small)).astype(np.uint8) * 255
    k = max(5, int(round(min(h, w) * 0.035)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, kernel)

    lab = cv2.cvtColor(cv2.GaussianBlur(bgr, (0, 0), 2.0), cv2.COLOR_BGR2LAB).astype(np.float32)
    grad = sum(np.hypot(cv2.Sobel(lab[..., c], cv2.CV_32F, 1, 0), cv2.Sobel(lab[..., c], cv2.CV_32F, 0, 1))
               for c in range(3))
    edges = (grad > np.percentile(grad, 90)).astype(np.uint8) * 255
    split = cv2.bitwise_and(cand, cv2.bitwise_not(cv2.dilate(edges, np.ones((3, 3), np.uint8))))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(split, 4)
    ax, ay = anchor if anchor else (w // 2, h // 2)
    centre = np.zeros((h, w), np.uint8)
    cv2.circle(centre, (int(ax), int(ay)), int(0.18 * min(h, w)), 255, -1)
    centre = centre > 0
    keep = np.zeros((h, w), np.uint8)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < 0.01 * h * w:
            continue
        comp = labels == i
        under = np.count_nonzero(comp & centre)
        if under >= 0.05 * centre.sum() or under >= 0.3 * stats[i, cv2.CC_STAT_AREA]:
            keep[comp] = 255
    keep = cv2.bitwise_and(cv2.morphologyEx(keep, cv2.MORPH_CLOSE, kernel), cand)
    if np.count_nonzero(keep) < BODY_MIN_FRAC * h * w:
        keep = _colour_body(skin, cand, k, h, w)
    return _fill_holes(keep)


def _box_centre(roi):
    x, y, rw, rh = roi
    return x + rw / 2, y + rh / 2


def edge_sharpness(bgr, mask):
    """How crisp the outline is: mean chroma gradient on the boundary relative to the colour step
    between the wound and the skin around it. Blur spreads the step over many pixels and lowers it."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    mag = sum(np.hypot(cv2.Sobel(lab[..., c], cv2.CV_32F, 1, 0, ksize=3),
                       cv2.Sobel(lab[..., c], cv2.CV_32F, 0, 1, ksize=3)) for c in (1, 2))
    k = max(3, int(min(mask.shape) * 0.006) | 1)
    band = (cv2.dilate(mask, np.ones((k, k), np.uint8)) > 0) & (cv2.erode(mask, np.ones((k, k), np.uint8)) == 0)
    ring = (cv2.dilate(mask, np.ones((31, 31), np.uint8)) > 0) & (mask == 0)
    if not band.any() or not ring.any():
        return 0.0
    step = np.hypot(*(lab[mask > 0].mean(0) - lab[ring].mean(0))[1:])
    return float(mag[band].mean() / (step + 1e-6))


def validate(raw, mask, body, conf, roi=None, bgr=None):
    """Return a REVIEW_REASONS key if the outline can't be trusted for measurement, else None.

    raw: the outline before it was clipped to the body; mask: the clipped, cleaned outline.
    """
    h, w = mask.shape[:2]
    body_px = int(np.count_nonzero(body))
    if body_px < BODY_MIN_FRAC * h * w:
        return "no-skin"
    m_px = int(np.count_nonzero(mask))
    if not m_px:
        return "low-confidence"
    raw_px = int(np.count_nonzero(raw))
    if raw_px and np.count_nonzero((raw > 0) & (body == 0)) / raw_px > MAX_LEAK:
        return "off-skin"
    if not roi and m_px > MAX_WOUND_OF_BODY * body_px:
        return "too-large"
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    pts = np.vstack(contours).reshape(-1, 2)
    on_edge = (pts[:, 0] <= 1) | (pts[:, 1] <= 1) | (pts[:, 0] >= w - 2) | (pts[:, 1] >= h - 2)
    if on_edge.mean() > MAX_EDGE_TOUCH:
        return "cut-off"
    if roi:
        bx, by, bw, bh = roi
        if m_px < MIN_OF_BOX * bw * bh:
            return "box-loose"  # only a fragment of the box was found to be wound
        cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        p = np.vstack(cs).reshape(-1, 2)
        on_box = ((np.abs(p[:, 0] - bx) <= 1) | (np.abs(p[:, 0] - (bx + bw - 1)) <= 1)
                  | (np.abs(p[:, 1] - by) <= 1) | (np.abs(p[:, 1] - (by + bh - 1)) <= 1))
        if on_box.mean() > MAX_ON_BOX:
            return "box-tight"
    d = max(5, int(min(h, w) * 0.03) | 1)
    around = (cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))) > 0) & (mask == 0)
    if around.any() and np.count_nonzero(around & (body > 0)) / np.count_nonzero(around) < MIN_SKIN_AROUND:
        return "off-skin"  # a wound is surrounded by skin; this outline borders the background
    if conf < (MIN_CONFIDENCE if roi else MIN_CONFIDENCE_AUTO):
        return "low-confidence"
    if bgr is not None and edge_sharpness(bgr, mask) < MIN_EDGE_SHARPNESS:
        return "blurry-edge"
    return None


# --------------------------------------------------------------------------- classical


def _restrict_to_roi(mask, roi):
    x, y, w, h = roi
    out = np.zeros_like(mask)
    out[y : y + h, x : x + w] = mask[y : y + h, x : x + w]
    return out


def _skin_distance(lab, sample_mask):
    """Robust per-pixel colour distance from the 'healthy skin' sample (median/MAD z-score)."""
    samples = lab[sample_mask].astype(np.float32)
    med = np.median(samples, axis=0)
    mad = np.median(np.abs(samples - med), axis=0) * 1.4826 + 2.0
    z = (lab.astype(np.float32) - med) / mad
    weights = np.array([0.35, 1.0, 1.0], np.float32)  # L counts less: lighting varies
    return np.sqrt(((z * weights) ** 2).sum(axis=2))


def _wound_score(lab, sample_mask):
    """Directional wound evidence relative to this patient's own healthy skin (robust z-scores in Lab).

    Wound tissue differs from skin in known directions: redder (granulation, scab), darker (scab,
    necrosis) or more yellow (slough). Being paler or whiter than the skin (healed or scaly skin,
    reflections, pale skin under cool light) is not wound evidence, so it scores zero.
    """
    samples = lab[sample_mask].astype(np.float32)
    med = np.median(samples, axis=0)
    mad = np.median(np.abs(samples - med), axis=0) * 1.4826 + np.array([3.0, 1.5, 1.5], np.float32)
    z = (lab.astype(np.float32) - med) / mad
    darker = np.maximum(0, -z[..., 0]) * 0.45
    redder = np.maximum(0, z[..., 1])
    yellow = np.maximum(0, z[..., 2]) * 0.6
    bluish = np.maximum(0, -z[..., 2]) * 0.25  # dark necrotic/purplish tissue
    # Colour purity relative to brightness (like HSV saturation). Pink or erythematous skin around a
    # wound is redder than pale skin but stays bright and washed-out; scab, granulation and slough are
    # deeply coloured for their brightness. Measured against the same skin sample, so skin tone and
    # warm lighting set the baseline.
    sat = _relative_chroma(lab)
    s_med = np.median(sat[sample_mask])
    s_mad = np.median(np.abs(sat[sample_mask] - s_med)) * 1.4826 + 0.012
    saturated = np.maximum(0, (sat - s_med) / s_mad) * 0.5
    return np.sqrt(darker ** 2 + redder ** 2 + yellow ** 2 + bluish ** 2 + saturated ** 2)


def _relative_chroma(lab):
    """Lab chroma divided by lightness (8-bit OpenCV Lab): a lighting-tolerant saturation measure."""
    lab = lab.astype(np.float32)
    return np.hypot(lab[..., 1] - 128, lab[..., 2] - 128) / (lab[..., 0] + 25)


def clean_mask(mask):
    """Morphological clean-up, keep the largest component, fill holes."""
    k = max(3, int(round(min(mask.shape[:2]) * 0.006)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    m = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = np.zeros_like(m)
    if contours:
        c = max(contours, key=cv2.contourArea)
        cv2.drawContours(out, [c], -1, 255, thickness=cv2.FILLED)
    return out


def trim_epithelial_margin(bgr, mask, keep=None):
    """Drop pink/pale (epithelialising, i.e. healed) pixels from the outer band of the mask.

    Wound-bed tissue (red granulation, yellow slough, dark necrosis) in the band is kept. ``keep``
    marks further pixels to keep (crust/scab judged against the patient's own skin), since crust is
    often less saturated than the absolute HSV rule expects.
    """
    if not mask.any():
        return mask
    k = max(5, int(round(min(mask.shape[:2]) * 0.02)) | 1)
    band = (mask > 0) & (cv2.erode(mask, np.ones((k, k), np.uint8)) == 0)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0].astype(int), hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    bed = (v < 70) | ((h >= 14) & (h <= 40) & (s > 60)) | (((h < 14) | (h > 160)) & (s > GRANULATION_MIN_S))
    if keep is not None:
        bed |= keep
    out = mask.copy()
    out[band & ~bed] = 0
    return clean_mask(out)


def _pick_component(binary):
    """Choose the component that is large and close to the image centre."""
    n, labels, stats, cents = cv2.connectedComponentsWithStats(binary, 8)
    if n <= 1:
        return np.zeros_like(binary)
    h, w = binary.shape
    diag = np.hypot(w, h)
    best, best_score = 0, -1.0
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 0.001 * h * w:
            continue
        dist = np.hypot(cents[i][0] - w / 2, cents[i][1] - h / 2) / diag
        score = area * (1.0 - dist) ** 3
        # Calibration stickers / rulers are near-perfect rectangles or circles; wounds are not.
        comp = (labels == i).astype(np.uint8)
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        (_, _), (rw, rh), _ = cv2.minAreaRect(cnts[0])
        (_, _), rad = cv2.minEnclosingCircle(cnts[0])
        rect_fill = area / max(1.0, rw * rh)
        circ_fill = area / max(1.0, np.pi * rad * rad)
        if rect_fill > 0.93 or circ_fill > 0.93:
            score *= 0.1
        # Floors, clothing and furniture run off the photo; a measurable wound lies inside it.
        bx, by, bw, bh = stats[i, :4]
        edges = (bx <= 1) + (by <= 1) + (bx + bw >= w - 1) + (by + bh >= h - 1)
        if edges:
            score *= 0.15 ** edges
        if score > best_score:
            best, best_score = i, score
    return (labels == best).astype(np.uint8) * 255 if best else np.zeros_like(binary)


def _box_crust(bgr, body, sroi):
    """Add dark crust / scab inside a drawn box to the region searched for the wound.

    ``body_region`` keeps skin plus red/yellow wound-bed colours and fills enclosed holes. A dark,
    low-saturation scab is neither skin- nor wound-bed-coloured, and when shadow along the limb's edge
    also falls outside the skin map, the scab is not an enclosed hole either: it is then treated as
    background and can never be found, however carefully the box is drawn. Inside the box only,
    pixels much darker than this patient's own skin (``CRUST_DARKER_L``) that touch the body are added.
    Near-black background is never added, and a dark object lying apart from the limb does not touch it.
    Every outline found this way still goes through the same validation.
    """
    h, w = body.shape[:2]
    x, y, rw, rh = sroi
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    skin = adaptive_skin(bgr) & (body > 0)
    pad = max(6, int(0.15 * max(rw, rh)))
    frame = np.zeros((h, w), bool)
    frame[max(0, y - pad) : y + rh + pad, max(0, x - pad) : x + rw + pad] = True
    frame[y : y + rh, x : x + rw] = False
    ref = lab[skin & frame] if np.count_nonzero(skin & frame) >= 300 else lab[skin]
    if len(ref) < 50:
        return body
    skin_l = float(np.median(ref[:, 0]))
    box = np.zeros((h, w), bool)
    box[y : y + rh, x : x + rw] = True
    crust = box & (body == 0) & (lab[..., 0] < skin_l - CRUST_DARKER_L) & (lab[..., 0] >= NEAR_BLACK_L)
    crust = cv2.morphologyEx(crust.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if not crust.any():
        return body
    n, cc = cv2.connectedComponents(crust, connectivity=8)
    touching = np.unique(cc[(cv2.dilate(body, np.ones((5, 5), np.uint8)) > 0) & (crust > 0)])
    out = body.copy()
    out[np.isin(cc, touching[touching > 0])] = 255
    return out


def _with_shaded_skin(bgr, body, sroi, sample):
    """``body`` plus shadowed skin around a drawn box: pixels with this patient's skin chroma (within
    the colour spread of real skin), darker than the skin but not near-black, connected to the body.
    Used only to judge whether an outline is surrounded by skin, never as a place to look for wound."""
    if sample is None or not sample.any():
        return body
    h, w = body.shape[:2]
    x, y, rw, rh = sroi
    pad = max(10, int(0.5 * max(rw, rh)))
    zone = np.zeros((h, w), bool)
    zone[max(0, y - pad) : y + rh + pad, max(0, x - pad) : x + rw + pad] = True
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    med = np.median(lab[sample], axis=0)
    ab = np.hypot(lab[..., 1] - med[1], lab[..., 2] - med[2])
    shade = zone & (body == 0) & (ab < 6) & (lab[..., 0] < med[0]) & (lab[..., 0] >= NEAR_BLACK_L)
    shade = cv2.morphologyEx(shade.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if not shade.any():
        return body
    n, cc = cv2.connectedComponents(shade, connectivity=8)
    touching = np.unique(cc[(cv2.dilate(body, np.ones((5, 5), np.uint8)) > 0) & (shade > 0)])
    out = body.copy()
    out[np.isin(cc, touching[touching > 0])] = 255
    return out


def _borders_tissue(lab, mask, body, sample, sroi=None):
    """True when the off-body pixels just outside an outline are mostly more wound-like tissue,
    shadowed skin (same chroma as the skin, darker) or, inside the drawn box, very dark tissue such as
    the darkest crust, rather than the background beyond the limb. The outline is rejected either way;
    this only decides the wording: its true edge is uncertain rather than running onto the background."""
    h, w = mask.shape[:2]
    d = max(5, int(min(h, w) * 0.03) | 1)
    around = (cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))) > 0) & (mask == 0) & (body == 0)
    if not around.any() or sample is None or not sample.any():
        return False
    labf = lab.astype(np.float32)
    med = np.median(labf[sample], axis=0)
    ab = np.hypot(labf[..., 1] - med[1], labf[..., 2] - med[2])
    tissue = (labf[..., 0] >= NEAR_BLACK_L) & ((ab < 9) | (_wound_score(lab, sample) >= WOUND_Z))
    if sroi:
        x, y, rw, rh = sroi
        inbox = np.zeros((h, w), bool)
        inbox[y : y + rh, x : x + rw] = True
        tissue |= inbox & (labf[..., 0] < NEAR_BLACK_L)
    return np.count_nonzero(around & tissue) >= 0.6 * np.count_nonzero(around)


def classical_segment(bgr, roi=None, detailed=False):
    """Classical OpenCV wound outline. Returns (mask, method, confidence) or, with ``detailed``,
    (mask, method, confidence, review_reason)."""
    H, W = bgr.shape[:2]
    scale = min(1.0, WORK_SIZE / max(H, W))
    small = cv2.resize(bgr, (int(W * scale), int(H * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else bgr.copy()
    h, w = small.shape[:2]
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    lab = cv2.cvtColor(blur, cv2.COLOR_BGR2LAB)
    method = "opencv-roi" if roi else "opencv-auto"

    def result(mask_small, conf, reason):
        if reason is not None:  # never measure an outline we can't trust
            log.info("Outline rejected: %s", reason)
            out = (np.zeros((H, W), np.uint8), f"{REVIEW_METHOD}:{reason}", round(float(conf), 3))
        else:
            mask = cv2.resize(mask_small, (W, H), interpolation=cv2.INTER_LINEAR) if scale < 1 else mask_small
            out = (np.where(mask > 127, 255, 0).astype(np.uint8), method, round(float(conf), 3))
        return out + (reason,) if detailed else out

    sroi = None
    if roi:
        x, y, rw, rh = (int(round(v * scale)) for v in roi)
        x, y = max(0, x), max(0, y)
        rw, rh = max(2, min(rw, w - x)), max(2, min(rh, h - y))
        sroi = (x, y, rw, rh)

    # 1. Where is the patient? Everything outside the body region is background.
    body = body_region(small, _box_centre(sroi) if sroi else None)
    if np.count_nonzero(body) < BODY_MIN_FRAC * h * w:
        return result(None, 0.0, "no-skin")
    if sroi:
        body = _box_crust(blur, body, sroi)
    on_body = body > 0
    skin = adaptive_skin(blur) & on_body

    # 2. Healthy-skin reference: skin pixels in a frame around the box, or all skin on the body.
    #    Never the raw image border, which may be background, floor or clothing.
    frame = np.zeros((h, w), bool)
    if sroi:
        x, y, rw, rh = sroi
        pad = max(6, int(0.15 * max(rw, rh)))
        frame[max(0, y - pad) : y + rh + pad, max(0, x - pad) : x + rw + pad] = True
        frame[y : y + rh, x : x + rw] = False
    else:  # all skin on the body (wound-bed colours are not skin-coloured, so they are left out)
        frame[:] = True
    sample = (cv2.erode(skin.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & frame
    if sample.sum() < 300:
        sample = cv2.erode(skin.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    if sample.sum() < 50:
        return result(None, 0.0, "no-skin")

    region = on_body.copy()
    if sroi:
        x, y, rw, rh = sroi
        box = np.zeros((h, w), bool)
        box[y : y + rh, x : x + rw] = True
        region &= box
    if not region.any():
        return result(None, 0.0, "no-skin")

    ref = {}  # the skin reference finally used, for the reason check at the end

    def score(sample):
        """Colour distance from the skin sample, and the wound seed it implies."""
        dist = _wound_score(lab, sample)
        # The skin-colour rule also accepts reddish-brown scab and pink wound edges, which then pull
        # the 'healthy skin' reference toward the wound. Drop clearly wound-like pixels from the
        # reference (robust z > 2.5) and score again, so the reference is the patient's actual skin.
        trimmed = sample & (dist < WOUND_Z)
        if trimmed.sum() >= max(50, 0.4 * sample.sum()):
            sample = trimmed
            dist = _wound_score(lab, sample)
        ref["sample"] = sample
        dist[~on_body] = 0  # background is never wound evidence
        dist8 = cv2.normalize(np.clip(dist, 0, np.percentile(dist[on_body], 99.5)), None, 0, 255,
                              cv2.NORM_MINMAX).astype(np.uint8)
        # Shadowed skin: same hue as the skin sample, only darker. Never a wound seed.
        med = np.median(lab[sample].astype(np.float32), axis=0)
        ab = np.hypot(lab[..., 1].astype(np.float32) - med[1], lab[..., 2].astype(np.float32) - med[2])
        shadow = skin & (lab[..., 0] < med[0] - 12) & (ab < 9)
        thr, _ = cv2.threshold(dist8[region].reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        thr = max(thr, 40)  # never call near-skin colours wound
        strong = cv2.morphologyEx(((dist8 > thr) & region & ~shadow).astype(np.uint8) * 255,
                                  cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        core = _pick_component(strong)
        # Hysteresis: Otsu keeps only the most distinct pixels, which on a textured wound (crust with
        # fibrin, a scab with lighter edges) break into separate islands. Weaker but still clear wound
        # evidence that is connected to strong pixels belongs to the same wound; weak pixels with no
        # strong support (pale-skin noise, creases) are dropped. dist8 is stretched per image, so
        # growth starts only from a credible core - clearly wound-like against the patient's own skin
        # (median robust z >= WOUND_Z). On unwounded skin the 'strong' pixels are stretched noise and
        # the result is exactly the strong core, as without hysteresis.
        if not core.any() or np.median(dist[core > 0]) < WOUND_Z:
            return dist, core, float(med[0])
        weak = ((dist8 > max(0.5 * thr, 26)) & region & ~shadow).astype(np.uint8)
        weak = cv2.morphologyEx(weak, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) | (strong > 0)
        n, cc = cv2.connectedComponents(weak, connectivity=8)
        support = np.bincount(cc[strong > 0].ravel(), minlength=n)
        sizes = np.bincount(cc.ravel(), minlength=n)
        # A component counts only if strong pixels make up a real part of it (>= 15 %); otherwise a
        # few strong specks would license a large sweep of merely off-tone skin.
        ok = (support > 0) & (support >= 0.15 * sizes)
        ok[0] = False
        grown = (ok[cc]).astype(np.uint8) * 255
        seed = _pick_component(grown) if grown.any() else core
        if seed.any() and grown.any():
            # Abrasions and crusts break into fragments a few pixels apart (skin bridges, fibrin
            # strands). Supported fragments within a small gap of the chosen one are the same wound.
            g = max(3, int(round(min(h, w) * 0.025)) | 1)
            near = cv2.dilate(seed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * g + 1, 2 * g + 1))) > 0
            touch = np.unique(cc[near & (grown > 0)])
            frag = np.isin(cc, touch[touch > 0]) & (grown > 0)
            if frag.sum() <= 1.6 * np.count_nonzero(seed):  # fragments, not a second large region
                bridged = cv2.morphologyEx((frag | (seed > 0)).astype(np.uint8) * 255, cv2.MORPH_CLOSE,
                                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (g, g)))
                seed = np.where(region & ~shadow, bridged, 0).astype(np.uint8)
                seed = _pick_component(seed) if seed.any() else seed
        if np.count_nonzero(seed) >= 0.35 * np.count_nonzero(on_body):
            seed = core  # growth swallowed the limb: keep the strong core only
        return dist, seed, float(med[0])

    dist, seed, skin_l = score(sample)
    if seed.any():
        # Re-sample healthy skin from a ring right around the first candidate: that is the skin the
        # wound must stand out from, and it keeps skin-coloured floors or furniture out of the reference.
        d = max(9, int(round(min(h, w) * 0.07)) | 1)
        near = cv2.dilate(seed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d)))
        gap = cv2.dilate(seed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d // 3 | 1, d // 3 | 1)))
        ring = skin & (near > 0) & (gap == 0) & (dist < WOUND_Z)  # wound-like pixels are not reference skin
        if ring.sum() >= 300:
            dist2, seed2, skin_l2 = score(ring)
            # The ring only refines the reference skin for the candidate it surrounds. A re-scored seed that
            # lies mostly outside the first candidate is a different region, picked because the ring took in
            # unusual skin (e.g. a pale healing rim): that is a relocation, not a refinement, so keep the first.
            if seed2.any() and np.count_nonzero((seed2 > 0) & (near > 0)) >= RESAMPLE_MIN_OVERLAP * np.count_nonzero(seed2):
                dist, seed, skin_l = dist2, seed2, skin_l2

    if not seed.any() and not sroi:
        return result(None, 0.0, "low-confidence")

    # 3. GrabCut refinement; off-body pixels are fixed as background in every mode.
    gc = np.full((h, w), cv2.GC_BGD, np.uint8)
    if sroi:
        x, y, rw, rh = sroi
        in_box = np.zeros((h, w), bool)
        in_box[y : y + rh, x : x + rw] = True
        if np.count_nonzero(seed) < 0.1 * np.count_nonzero(in_box & on_body):
            # Nothing in the box clearly stands out (e.g. a diffuse ulcer filling the box): start
            # from the box itself, the way a rectangle-initialised GrabCut would, but on the skin only.
            seed = np.zeros_like(seed)
            gc[in_box] = cv2.GC_PR_FGD
        else:
            gc[in_box] = cv2.GC_PR_BGD
    else:
        grown = cv2.dilate(seed, np.ones((15, 15), np.uint8), iterations=2)
        gc[grown > 0] = cv2.GC_PR_BGD
    gc[seed > 0] = cv2.GC_PR_FGD
    core = cv2.erode(seed, np.ones((5, 5), np.uint8), iterations=2)
    gc[core > 0] = cv2.GC_FGD
    gc[~on_body] = cv2.GC_BGD
    try:
        bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
        if not ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).any() or not ((gc == cv2.GC_BGD) | (gc == cv2.GC_PR_BGD)).any():
            raise cv2.error("nothing to separate")
        cv2.setRNGSeed(RNG_SEED)  # GrabCut seeds its colour models randomly: fix it
        cv2.grabCut(small, gc, None, bgd, fgd, 5, cv2.GC_INIT_WITH_MASK)
        raw = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    except cv2.error as exc:
        log.warning("GrabCut failed (%s); using threshold seed", exc)
        raw = seed

    # A box drawn on the background, or a seed that grew off the skin, shows up as leakage here.
    raw_unclipped = raw.copy()
    if sroi:
        x, y, rw, rh = sroi
        boxed = np.zeros((h, w), np.uint8)
        boxed[y : y + rh, x : x + rw] = 255
        raw_unclipped = np.where(boxed > 0, raw, 0).astype(np.uint8)
    # Band pixels kept by evidence: clearly wound-like for this patient AND darker than the skin
    # (crust, scab). New epithelium is bright pink - redder than skin but not darker - and is trimmed.
    crust = (dist >= WOUND_Z) & (lab[..., 0].astype(np.float32) < skin_l - CRUST_DARKER_L)
    mask_small = trim_epithelial_margin(blur, clean_mask(np.where(on_body, raw, 0).astype(np.uint8)), crust)
    if not mask_small.any():
        mask_small = clean_mask(np.where(on_body, seed, 0).astype(np.uint8))
    mask_small = np.where(on_body, mask_small, 0).astype(np.uint8)  # boundary stays on the skin

    # Confidence: how separable inside vs. a ring outside the boundary (on the skin) are.
    conf = 0.0
    if mask_small.any():
        ring = (cv2.dilate(mask_small, np.ones((15, 15), np.uint8), iterations=2) > 0) & (mask_small == 0) & on_body
        inside = dist[mask_small > 0].mean()
        outside = dist[ring].mean() if ring.any() else dist[on_body].mean()
        conf = float(np.clip((inside - outside) / (inside + 1e-6), 0, 1))

    # For the checks on what surrounds the outline, shadowed skin next to it is still skin (it has the
    # skin's own chroma, only darker); the search region above is not widened by it.
    check_body = _with_shaded_skin(blur, body, sroi, ref.get("sample")) if sroi else body
    reason = validate(raw_unclipped, mask_small, check_body, conf, sroi, blur)
    narrowed = False  # True when only the clearly wound-like core of the first outline was kept
    if reason is None and np.count_nonzero(dist[mask_small > 0] >= WOUND_Z) < MIN_WOUND_COVERAGE * np.count_nonzero(mask_small):
        # The separation score compares mean wound evidence inside vs. just outside the outline, so a strongly
        # coloured wound can carry a large sweep of healthy skin with it. Measured directly: an outline that is
        # mostly skin-like (below MIN_WOUND_COVERAGE clearly wound-like pixels) is not a wound edge.
        reason = "mostly-skin"
        # Usually the wound was found but GrabCut also took in reddened skin around it (inflamed or irritated
        # periwound skin is wound-coloured only faintly). Fall back to the clearly wound-like core inside that
        # outline; it is accepted only if it passes every check on its own, so a real failure stays a failure.
        core_m = _wound_core(dist, mask_small, h, w)
        if core_m is not None:
            # Separation is measured against the skin outside the first outline: the band between the core and
            # that outline is the reddened skin just excluded as not wound-like, and is not healthy skin either.
            ring = (cv2.dilate(mask_small, np.ones((15, 15), np.uint8), iterations=2) > 0) & (mask_small == 0) & on_body
            inside = dist[core_m > 0].mean()
            outside = dist[ring].mean() if ring.any() else dist[on_body].mean()
            conf2 = float(np.clip((inside - outside) / (inside + 1e-6), 0, 1))
            if (validate(core_m, core_m, check_body, conf2, sroi, blur) is None
                    and np.count_nonzero(dist[core_m > 0] >= WOUND_Z) >= MIN_WOUND_COVERAGE * np.count_nonzero(core_m)):
                log.info("Outline narrowed to the clearly wound-like core (%d -> %d px)",
                         np.count_nonzero(mask_small), np.count_nonzero(core_m))
                mask_small, conf, reason = core_m, conf2, None
                narrowed = True
        if reason == "mostly-skin" and _stands_out_locally(lab, mask_small, adaptive_skin(blur) & on_body, h, w):
            # A pale, healing wound (new pink tissue) under uneven light: against the skin of the whole limb it
            # is not clearly wound-like, but against the skin right around it the whole outline clearly is.
            log.info("Outline kept: it stands out clearly from the skin right around it")
            reason = None
    if (reason == "blurry-edge" and SOFT_EDGE_TIGHTEN and mask_small.any()
            and edge_sharpness(blur, mask_small) >= TIGHTEN_MIN_FIRST):
        # A soft outline edge usually means the outline also took in the reddened, inflamed skin around the
        # wound, whose colour fades gradually into normal skin; the wound bed itself has a crisp edge. Tighten
        # to the clearly wound-like core at increasing strictness and keep the first one that passes every
        # check on its own (edge sharpness included), so a genuinely blurred photo is still refused.
        ring = (cv2.dilate(mask_small, np.ones((15, 15), np.uint8), iterations=2) > 0) & (mask_small == 0) & on_body
        outside = dist[ring].mean() if ring.any() else dist[on_body].mean()
        # Take the loosest passing level whose edge is clearly crisp (the wound bed's own edge); stricter levels
        # only cut into the textured wound bed. A level that merely scrapes past the blur limit is not enough:
        # inside a truly blurred photo every contour is soft, so nothing clearly crisp exists and it stays refused.
        passing = []
        for z in TIGHTEN_Z:
            core_t = _wound_core(dist, mask_small, h, w, z)
            if core_t is None or np.count_nonzero(core_t) < TIGHTEN_MIN_KEEP * np.count_nonzero(mask_small):
                continue
            inside = dist[core_t > 0].mean()
            conf_t = float(np.clip((inside - outside) / (inside + 1e-6), 0, 1))
            if (validate(core_t, core_t, check_body, conf_t, sroi, blur) is None
                    and np.count_nonzero(dist[core_t > 0] >= WOUND_Z) >= MIN_WOUND_COVERAGE * np.count_nonzero(core_t)):
                if edge_sharpness(blur, core_t) >= TIGHTEN_CRISP:
                    passing.append((z, core_t, conf_t))
                    break
        if passing:
            z, core_t, conf_t = passing[0]
            log.info("Soft-edged outline tightened to the wound bed (%d -> %d px, z >= %.1f)",
                     np.count_nonzero(mask_small), np.count_nonzero(core_t), z)
            mask_small, conf, reason = core_t, conf_t, None
            narrowed = True
    if not sroi and (reason in ("low-confidence", "mostly-skin") or narrowed):
        # The colour score found no trustworthy edge, or only part of one (a narrowed core). Try the darkness
        # path; it must pass the same checks. In place of a narrowed core it is used only when it contains that
        # core and is not much larger: the same wound, outlined in full.
        dm, dconf, dl = _dark_region_segment(small, blur, body > 0)
        if dm is not None and validate(dm, dm, body, dconf, None, blur) is None:
            core_px = np.count_nonzero(mask_small) if narrowed else 0
            extra = (dm > 0) & (mask_small == 0)
            # What the darkness path adds to a narrowed core must itself be clearly darker than the skin around
            # it (more crust), not merely reddened skin beside a red wound.
            if not narrowed or (np.count_nonzero((dm > 0) & (mask_small > 0)) >= 0.8 * core_px
                                and np.count_nonzero(dm) <= 3 * core_px
                                and (not extra.any() or np.median(dl[extra]) >= DARK_MIN_MEDIAN_DL)):
                log.info("Outline found by the darkness path (%d px, confidence %.2f)", np.count_nonzero(dm), dconf)
                mask_small, conf, reason = dm, dconf, None
    if sroi and reason == "low-confidence" and not mask_small.any():
        reason = "none-in-box"  # nothing was found at all: there is no separation value to report
    elif sroi and reason == "off-skin" and mask_small.any() and _borders_tissue(lab, mask_small, body, ref.get("sample"), sroi):
        reason = "edge-unclear"  # bordered by more wound-like tissue or shadowed skin, not by the background
    if (reason in ("cut-off", "too-large", "off-skin") and not sroi and mask_small.any()
            and np.median(dist[mask_small > 0]) < WOUND_Z):
        # The outlined region is not clearly wound-like against the patient's skin (e.g. a lighting
        # gradient), so its shape is not the reason to report. If clearly wound-like tissue runs off
        # the photo, that is the reason (the wound is cut off); otherwise no wound stood out.
        reason = "low-confidence"
        # A large wound running off the photo is not enclosed by skin, so it may lie outside the body
        # region: look for wound-bed colours that are clearly wound-like, border the skin and touch the frame.
        raw_score = _wound_score(lab, ref["sample"]) if "sample" in ref else np.zeros((h, w), np.float32)
        clear = ((raw_score >= WOUND_Z) & _wound_tissue_pixels(blur)).astype(np.uint8)
        clear = cv2.morphologyEx(clear, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        kb = max(7, int(min(h, w) * 0.03) | 1)  # a pink rim or an edge cut may separate wound and skin
        near_body = cv2.dilate(body, np.ones((kb, kb), np.uint8)) > 0
        n, cc, stats, _ = cv2.connectedComponentsWithStats(clear, 8)
        for i in range(1, n):
            x, y, bw, bh, area = stats[i]
            if (area >= 0.01 * h * w and (x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1)
                    and (near_body & (cc == i)).any()):
                reason = "cut-off"
                break
    return result(mask_small, conf, reason)
