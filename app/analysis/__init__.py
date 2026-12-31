from .measurement import measure, render_overlay, tissue_map
from .segmentation import REVIEW_METHOD

MEASURE_KEYS = ("area_cm2", "perimeter_cm", "length_cm", "width_cm")
TISSUE_KEYS = ("granulation_pct", "slough_pct", "necrotic_pct", "epithelial_pct")


def analyze_image(bgr, segmenter, px_per_cm, roi=None):
    """Full pipeline: segment -> measure -> tissue composition -> overlay.

    A rejected outline (method ``needs-review:<reason>``) is not a measurement: its size and tissue
    shares are returned as None, never as 0 cm² or 0 %, so nothing downstream can read a failed
    detection as a closed wound.
    """
    mask, method, confidence = segmenter.segment(bgr, roi)
    m = measure(mask, px_per_cm)
    labels, pct = tissue_map(bgr, mask)
    overlay = render_overlay(bgr, mask, labels, m)
    if (method or "").startswith(REVIEW_METHOD) or not mask.any():
        m = {k: None for k in MEASURE_KEYS} | {k: v for k, v in m.items() if k not in MEASURE_KEYS}
        pct = {k: None for k in TISSUE_KEYS} | {k: v for k, v in pct.items() if k not in TISSUE_KEYS}
    return dict(mask=mask, overlay=overlay, method=method, confidence=confidence, **m, **pct)
