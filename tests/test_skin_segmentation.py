"""Wound segmentation is restricted to the patient's skin and refuses outlines it can't trust.

Scenes (tests/scenes.py) put a wound of known size on a limb over dark/grey backgrounds, next to
objects (black box, red cloth, skin-coloured floor, clothing), under shadows, for five skin tones.
"""
import os
import tempfile
from io import BytesIO

import cv2
import numpy as np
import pytest

from app import create_app
from app.analysis import analyze_image
from app.analysis.segmentation import REVIEW_METHOD, WoundSegmenter, body_region, classical_segment, review_message
from tests.scenes import SKIN_TONES, scene

SEG = WoundSegmenter(None)
PPC = 60.0


def iou(a, b):
    a, b = a > 0, b > 0
    return (a & b).sum() / max(1, (a | b).sum())


def check_on_skin(kw):
    img, gt, limb = scene(**kw)
    r = analyze_image(img, SEG, PPC)
    m = r["mask"] > 0
    assert r["method"] == "opencv-auto", (kw, r["method"])
    assert not (m & (limb == 0)).any(), "outline left the skin"         # never on background/objects
    assert iou(r["mask"], gt) > 0.9
    assert r["area_cm2"] == pytest.approx(6.0, rel=0.1)                 # measured from the validated mask


@pytest.mark.parametrize("tone", list(SKIN_TONES))
def test_dark_background_is_never_wound(tone):
    check_on_skin(dict(tone=tone))


@pytest.mark.parametrize("kw", [
    dict(tone="light", objects=("dark-box", "red-cloth", "brown-floor", "clothing")),
    dict(tone="dark", objects=("dark-box", "red-cloth", "brown-floor", "clothing")),
    dict(tone="light", shadow=True),
    dict(tone="dark", shadow=True),
    dict(tone="medium", background=(120, 120, 120)),
    dict(tone="tan", limb=0.4),
])
def test_objects_shadows_and_backgrounds(kw):
    check_on_skin(kw)


def test_body_region_excludes_background_and_objects():
    img, gt, limb = scene(tone="brown", objects=("dark-box", "red-cloth", "clothing"))
    body = body_region(img) > 0
    assert body[gt > 0].all()                                   # the wound lies on the body
    assert (body & (limb == 0)).sum() < 0.02 * body.sum()       # background, box, cloth stay out


def test_box_guided_outline_stays_on_skin():
    img, gt, limb = scene(tone="dark", objects=("dark-box",))
    ys, xs = np.nonzero(gt)
    roi = (xs.min() - 40, ys.min() - 40, np.ptp(xs) + 80, np.ptp(ys) + 80)
    r = analyze_image(img, SEG, PPC, roi)
    assert r["method"] == "opencv-roi" and iou(r["mask"], gt) > 0.9
    assert not ((r["mask"] > 0) & (limb == 0)).any()


def refused(img, roi=None):
    mask, method, conf, reason = SEG.segment_detailed(img, roi)
    assert method == f"{REVIEW_METHOD}:{reason}" and not mask.any()
    r = analyze_image(img, SEG, PPC, roi)
    assert r["area_cm2"] is None and r["granulation_pct"] is None      # nothing is measured, not even 0
    return reason


def test_unreliable_outlines_are_refused_not_measured():
    img, gt, _ = scene(tone="medium")
    assert refused(img, (20, 300, 150, 200)) == "no-skin"                 # box drawn on the background
    black = np.full((900, 1200, 3), 15, np.uint8)
    cv2.circle(black, (600, 450), 120, (40, 35, 170), -1)
    assert refused(black) == "no-skin"                                    # red object, no patient
    assert refused(scene(tone="medium", area=0.0001)[0]) == "low-confidence"   # skin, no wound
    big, _, _ = scene(tone="medium", area=20)
    assert refused(np.ascontiguousarray(big[:, 560:])) == "cut-off"      # wound runs off the photo
    assert refused(cv2.GaussianBlur(scene(tone="tan")[0], (0, 0), 8)) == "blurry-edge"
    ys, xs = np.nonzero(gt)
    tight = (xs.min() + 30, ys.min() + 30, np.ptp(xs) - 60, np.ptp(ys) - 60)
    assert refused(img, tight) == "box-tight"                             # box cuts through the wound


def test_review_messages():
    assert review_message("opencv-auto") is None and review_message(None) is None
    assert "background" in review_message("needs-review:off-skin")
    assert review_message("needs-review:unknown")                       # always some explanation


def test_upload_flow_asks_for_manual_correction():
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="")
    c = app.test_client()
    c.post("/register", data=dict(name="Ria", email="ria@x.io", password="password1"))
    c.post("/my/profile", data=dict(action="wound", location="Left shin", etiology=""))
    big, _, _ = scene(tone="brown", area=20)
    img = np.ascontiguousarray(big[:, 560:])                              # wound cut off by the frame
    r = c.post("/my/upload", data=dict(image=(BytesIO(cv2.imencode(".jpg", img)[1].tobytes()), "w.jpg"),
                                       px_per_cm="60"), content_type="multipart/form-data", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Manual correction needed" in page and "reach the edge of the photo" in page
    assert "Draw a box on this photo" in page and "0.00" not in page
    assert "Wound not fully in frame" in page                              # the specific reason
    ok, _, _ = scene(tone="brown")
    r = c.post("/my/upload", data=dict(image=(BytesIO(cv2.imencode(".jpg", ok)[1].tobytes()), "w.jpg"),
                                       px_per_cm="60"), content_type="multipart/form-data", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Manual correction needed" not in page and "Outline" in page


def _dark_crust_scene(seed):
    """Dark skin with an irregular dark crust (eschar) ringed by a pale rim: little colour difference from the
    skin, mainly darker. Returns (bgr, ground-truth mask)."""
    import cv2
    import numpy as np
    from scripts.validate_segmentation import _no_wound
    from tests.scenes import scene

    img, gt, _ = scene(tone="dark", seed=seed, landmarks=True)
    img = _no_wound(img, gt)
    h, w = gt.shape
    rng = np.random.default_rng(seed)
    t = np.linspace(0, 2 * np.pi, 40, endpoint=False)
    r = min(h, w) * 0.09 * (1 + 0.25 * np.sin(3 * t + seed) + 0.1 * rng.standard_normal(40))
    pts = np.stack([w / 2 + r * np.cos(t) * 1.3, h / 2 + r * np.sin(t)], 1).astype(np.int32)
    crust = np.zeros((h, w), np.uint8)
    cv2.fillPoly(crust, [pts], 255)
    rim = cv2.dilate(crust, np.ones((25, 25), np.uint8)) & ~crust
    out = img.astype(np.float32)
    out[rim > 0] = out[rim > 0] * 0.7 + np.array([150, 140, 190], np.float32) * 0.3   # pale pinkish rim
    out[crust > 0] = out[crust > 0] * 0.45 + np.array([40, 30, 60], np.float32) * 0.15  # dark, low-colour crust
    noise = rng.normal(0, 6, out.shape).astype(np.float32)
    return np.clip(out + noise * (crust[..., None] > 0), 0, 255).astype(np.uint8), crust


@pytest.mark.parametrize("seed", [1, 2, 4])
def test_dark_crust_on_dark_skin_is_outlined_automatically(seed):
    """A dark crust on darker skin barely differs from the skin in colour, only in lightness. The darkness
    path outlines it automatically, on the crust and not the pale rim around it."""
    import numpy as np

    img, gt = _dark_crust_scene(seed)
    mask, method, conf, reason = classical_segment(img, detailed=True)
    assert reason is None and method == "opencv-auto"
    inter = np.count_nonzero((mask > 0) & (gt > 0))
    assert inter / np.count_nonzero((mask > 0) | (gt > 0)) > 0.7


def test_darkness_path_never_outlines_unwounded_skin():
    """No wound: shadows, creases, freckles and dark objects beside the limb on every skin tone stay refused."""
    from scripts.validate_segmentation import _no_wound
    from tests.scenes import SKIN_TONES, scene

    for tone in SKIN_TONES:
        for shadow in (False, True):
            for objects in ((), ("dark-box",)):
                img, gt, _ = scene(tone=tone, seed=5, shadow=shadow, objects=objects, landmarks=True)
                mask, _, _, reason = classical_segment(_no_wound(img, gt), detailed=True)
                assert reason is not None and not mask.any(), (tone, shadow, objects)
