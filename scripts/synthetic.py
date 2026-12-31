"""Synthetic wound photographs with known ground-truth area, for demos and tests."""
import cv2
import numpy as np


def synthetic_wound(area_cm2, px_per_cm=60.0, size=(900, 1200), seed=0, slough=0.15, necrotic=0.05):
    """Return (bgr image, ground-truth mask). The wound is an irregular blob of the given area."""
    rng = np.random.default_rng(seed)
    h, w = size
    yy, xx = np.mgrid[0:h, 0:w]
    # Skin with a lighting gradient and fine texture
    base = np.array([125, 160, 205], np.float32)  # BGR skin tone
    light = 0.85 + 0.25 * (xx / w) - 0.1 * (yy / h)
    img = base[None, None, :] * light[..., None] + rng.normal(0, 4, (h, w, 3))

    # Irregular blob: radius modulated by low-frequency harmonics, scaled to the target area
    theta = np.linspace(0, 2 * np.pi, 360, endpoint=False)
    r = np.ones_like(theta)
    for k in (2, 3, 5):
        r += rng.uniform(0.04, 0.12) * np.sin(k * theta + rng.uniform(0, 2 * np.pi))
    cx, cy = w / 2 + rng.uniform(-40, 40), h / 2 + rng.uniform(-30, 30)
    target_px = area_cm2 * px_per_cm**2
    shape_area = 0.5 * np.sum(r**2) * (2 * np.pi / len(theta))
    r *= np.sqrt(target_px / shape_area)
    pts = np.stack([cx + r * np.cos(theta), cy + r * np.sin(theta)], 1).astype(np.int32)
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [pts], 255)

    # Wound bed: granulation red with texture, slough & necrotic patches
    bed = np.zeros((h, w, 3), np.float32)
    bed[:] = (55, 50, 175)
    bed += rng.normal(0, 10, (h, w, 3))
    patch = cv2.GaussianBlur(rng.random((h, w)).astype(np.float32), (0, 0), 25)
    patch = (patch - patch[mask > 0].min()) / (np.ptp(patch[mask > 0]) + 1e-6)
    bed[(patch > 1 - slough) & (mask > 0)] = (60, 195, 225)
    bed[(patch < necrotic) & (mask > 0)] = (30, 30, 35)
    img = np.where(mask[..., None] > 0, bed, img)
    # Soft pink rim (epithelialising edge) outside the wound, as on real wounds
    rim = cv2.dilate(mask, np.ones((9, 9), np.uint8)) & ~mask
    img[rim > 0] = img[rim > 0] * 0.6 + np.array([150, 140, 220]) * 0.4

    # 2 cm black calibration square in a corner
    s = int(round(2 * px_per_cm))
    cv2.rectangle(img, (30, h - 30 - s), (30 + s, h - 30), (25, 25, 25), cv2.FILLED)
    img = cv2.GaussianBlur(np.clip(img, 0, 255).astype(np.uint8), (3, 3), 0)
    return img, mask
