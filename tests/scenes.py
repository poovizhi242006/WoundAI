"""Synthetic test scenes for segmentation: a limb with a wound on a non-skin background.

Every scene has a known ground-truth wound mask, so tests can check that the detected wound
stays on the skin and that background, objects and shadows are never counted as wound.
"""
import cv2
import numpy as np

from scripts.synthetic import synthetic_wound

SKIN_TONES = {  # BGR, light to very dark
    "light": (170, 195, 232),
    "medium": (125, 160, 205),
    "tan": (85, 125, 175),
    "brown": (55, 85, 130),
    "dark": (38, 55, 85),
}


def scene(tone="medium", background=(18, 18, 20), area=6.0, seed=3, limb=0.62, objects=(), shadow=False,
          px_per_cm=60.0, landmarks=False):
    """Return (bgr, wound ground-truth mask, limb mask).

    ``limb``: fraction of the frame width covered by the limb (an ellipse around the wound).
    ``objects``: any of "dark-box", "red-cloth", "brown-floor", "clothing" placed near the limb.
    ``shadow``: a dark shadow band falling across the skin beside the wound.
    ``landmarks``: skin creases and freckles (fixed per ``seed``), as real skin has; photos of the same
    limb can then be aligned with each other.
    """
    img, gt = synthetic_wound(area, px_per_cm, seed=seed)
    img = img.astype(np.float32)
    h, w = gt.shape
    base = np.array(SKIN_TONES["medium"], np.float32)
    tone_bgr = np.array(SKIN_TONES[tone], np.float32)
    rim = cv2.dilate(gt, np.ones((9, 9), np.uint8))
    skin_px = rim == 0
    img[skin_px] = img[skin_px] * (tone_bgr / base)

    ys, xs = np.nonzero(gt)
    cx, cy = int(xs.mean()), int(ys.mean())
    limb_mask = np.zeros((h, w), np.uint8)
    cv2.ellipse(limb_mask, (cx, cy), (int(w * limb / 2), int(h * 0.62)), 8, 0, 360, 255, cv2.FILLED)
    limb_mask = cv2.GaussianBlur(limb_mask, (0, 0), 2)
    limb_mask = np.where(limb_mask > 127, 255, 0).astype(np.uint8)
    limb_mask[gt > 0] = 255

    if landmarks:
        lr = np.random.default_rng(seed + 500)
        keep_out = cv2.dilate(gt, np.ones((61, 61), np.uint8)) > 0
        marks = np.zeros((h, w), np.uint8)
        for _ in range(14):  # creases
            x0, y0 = lr.integers(0, w), lr.integers(0, h)
            ang, ln = lr.uniform(0, np.pi), lr.integers(60, 220)
            cv2.line(marks, (int(x0), int(y0)), (int(x0 + ln * np.cos(ang)), int(y0 + ln * np.sin(ang))), 255, 2)
        for _ in range(90):  # freckles
            cv2.circle(marks, (int(lr.integers(0, w)), int(lr.integers(0, h))), int(lr.integers(2, 6)), 255, -1)
        marks = (marks > 0) & ~keep_out & (limb_mask > 0)
        img[marks] *= 0.78

    rng = np.random.default_rng(seed + 100)
    bg = np.array(background, np.float32)[None, None, :] + rng.normal(0, 3, (h, w, 3))
    out = np.where(limb_mask[..., None] > 0, img, bg)
    lx0 = int(cx - w * limb / 2)  # left edge of the limb
    for obj in objects:
        if obj == "dark-box":      # black phone / box right beside the limb
            cv2.rectangle(out, (max(5, lx0 - 150), cy - 60), (max(60, lx0 - 20), cy + 140), (10, 12, 14), cv2.FILLED)
            cv2.rectangle(out, (max(5, lx0 - 150), cy - 60), (max(60, lx0 - 20), cy + 140), (60, 60, 60), 3)
        elif obj == "red-cloth":   # red fabric: wound-like colour, but not on the skin
            pts = np.array([[w - 5, cy - 200], [w - 170, cy - 120], [w - 140, cy + 90], [w - 5, cy + 160]], np.int32)
            red = np.zeros((h, w), np.uint8)
            cv2.fillPoly(red, [pts], 255)
            red &= ~limb_mask
            out[red > 0] = (40, 35, 170)
        elif obj == "brown-floor":  # dark wooden floor along the bottom
            floor = np.zeros((h, w), bool)
            floor[int(h * 0.88):] = True
            floor &= limb_mask == 0
            out[floor] = (35, 55, 85)
        elif obj == "clothing":    # dark navy sock/trouser across the top of the frame
            cloth = np.zeros((h, w), bool)
            cloth[: int(h * 0.12)] = True
            out[cloth] = (70, 35, 25)
    if shadow:  # soft dark band over the skin to the right of the wound
        sh = np.zeros((h, w), np.float32)
        x0 = cx + int(np.sqrt(gt.sum() / 255 / np.pi)) + 60
        cv2.rectangle(sh, (x0, 0), (x0 + 120, h), 1.0, cv2.FILLED)
        sh = cv2.GaussianBlur(sh, (0, 0), 18) * (limb_mask > 0)
        out = out * (1 - 0.55 * sh[..., None])
    out = cv2.GaussianBlur(np.clip(out, 0, 255).astype(np.uint8), (3, 3), 0)
    return out, gt, limb_mask


def add_ruler(img, px_per_cm, length_cm=8, angle=0.0, at=(0.08, 0.80), tone=(235, 235, 230)):
    """Paste a millimetre ruler (light strip, dark ticks: 1 mm short, 5 mm medium, 1 cm long) onto a copy
    of ``img``, rotated by ``angle`` degrees, with its top-left corner near fraction ``at`` of the frame."""
    out = img.copy()
    mm = px_per_cm / 10
    lw, lh = int(round(length_cm * px_per_cm + 2 * mm)), int(round(1.6 * px_per_cm))
    strip = np.full((lh, lw, 3), tone, np.uint8)
    for i in range(int(length_cm * 10) + 1):
        x = int(round(mm + i * mm))
        tick = 0.45 if i % 10 == 0 else 0.3 if i % 5 == 0 else 0.18
        cv2.line(strip, (x, 0), (x, int(lh * tick)), (30, 30, 30), max(1, int(round(mm * 0.18))))
    alpha = np.full((lh, lw), 255, np.uint8)
    rot = cv2.getRotationMatrix2D((lw / 2, lh / 2), angle, 1.0)
    cos, sin = abs(rot[0, 0]), abs(rot[0, 1])
    nw, nh = int(lh * sin + lw * cos), int(lh * cos + lw * sin)
    rot[0, 2] += nw / 2 - lw / 2
    rot[1, 2] += nh / 2 - lh / 2
    strip = cv2.warpAffine(strip, rot, (nw, nh), flags=cv2.INTER_LINEAR)
    alpha = cv2.warpAffine(alpha, rot, (nw, nh), flags=cv2.INTER_NEAREST)
    h, w = out.shape[:2]
    x0, y0 = int(at[0] * w), int(at[1] * h)
    x1, y1 = min(w, x0 + nw), min(h, y0 + nh)
    sub = alpha[: y1 - y0, : x1 - x0] > 0
    out[y0:y1, x0:x1][sub] = strip[: y1 - y0, : x1 - x0][sub]
    return out


def add_sticker(img, px_per_cm, diameter_cm=2.0, at=(0.85, 0.15), colour=(245, 245, 245), shape="circle"):
    """Paste a plain round (or square) calibration sticker of known size onto a copy of ``img``."""
    out = img.copy()
    h, w = out.shape[:2]
    c = (int(at[0] * w), int(at[1] * h))
    r = diameter_cm * px_per_cm / 2
    if shape == "circle":
        cv2.circle(out, c, int(round(r)), colour, cv2.FILLED, lineType=cv2.LINE_AA)
    else:
        cv2.rectangle(out, (int(c[0] - r), int(c[1] - r)), (int(c[0] + r), int(c[1] + r)), colour, cv2.FILLED)
    return out
