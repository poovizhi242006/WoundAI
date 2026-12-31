"""Find a ruler or a calibration sticker in a wound photo and *suggest* a scale.

Nothing here sets a measurement. The result is a suggestion (a line drawn on the photo and the
length in cm it is believed to cover) that the person must check against their ruler and confirm;
only a confirmed scale turns the wound outline into cm². When nothing is found, the person can
still mark the ruler by hand.

Ruler: a long straight edge with evenly spaced tick marks beside it. The finest regular spacing is
taken to be 1 mm (wound rulers and tape measures are marked in millimetres), and the suggested
line spans whole centimetres of ticks, so it is easy to see whether it lines up.

Sticker: a round or square patch of one uniform colour that is not a skin or wound colour (white,
blue, green, ...). Its diameter / side is suggested as the configured sticker size.
"""
import cv2
import numpy as np

MIN_TICK_PX = 3.0          # finer spacing cannot be resolved reliably
MAX_TICK_PX = 80.0
MIN_TICKS = 15             # a ruler shows many ticks; a few repeated creases do not
MIN_PEAK_RATIO = 7.0       # spectral peak vs. typical spectrum: clear periodicity only
WORK = 1400                # analysis size (longest side)


def detect_reference(bgr, sticker_cm=2.0):
    """Return a suggestion dict or None.

    {kind: 'ruler'|'sticker', p1: [x, y], p2: [x, y] (original pixels), cm, px_per_cm, strength, note}
    """
    if bgr is None or bgr.size == 0:
        return None
    h, w = bgr.shape[:2]
    s = min(1.0, WORK / max(h, w))
    small = cv2.resize(bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else bgr
    found = _ruler(small) or _sticker(small, sticker_cm)
    if not found:
        return None
    p1, p2 = (np.array(found["p1"]) / s), (np.array(found["p2"]) / s)
    length = float(np.hypot(*(p2 - p1)))
    found.update(p1=[round(float(p1[0]), 1), round(float(p1[1]), 1)],
                 p2=[round(float(p2[0]), 1), round(float(p2[1]), 1)],
                 px_per_cm=round(length / found["cm"], 2))
    return found


# --------------------------------------------------------------------------- ruler
def _profile(gray, p0, u, n, d, length):
    t = np.arange(0, length, 1.0, dtype=np.float32)
    xs = (p0[0] + t * u[0] + d * n[0]).astype(np.float32)
    ys = (p0[1] + t * u[1] + d * n[1]).astype(np.float32)
    ok = (xs >= 0) & (ys >= 0) & (xs < gray.shape[1] - 1) & (ys < gray.shape[0] - 1)
    if ok.mean() < 0.98:
        return None
    return cv2.remap(gray, xs.reshape(1, -1), ys.reshape(1, -1), cv2.INTER_LINEAR).ravel()


def _spectrum(prof):
    k = max(9, int(MAX_TICK_PX * 1.5) | 1)
    detr = prof - np.convolve(prof, np.ones(k) / k, mode="same")
    detr = detr[k:-k] if len(detr) > 3 * k else detr
    detr = detr * np.hanning(len(detr))
    n = 1 << int(np.ceil(np.log2(len(detr) * 8)))
    mag = np.abs(np.fft.rfft(detr, n))
    freqs = np.fft.rfftfreq(n)
    return freqs, mag, detr


def _ruler(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    h, w = gray.shape
    edges = cv2.Canny(cv2.GaussianBlur(gray.astype(np.uint8), (3, 3), 0), 60, 160)
    min_len = 0.18 * min(h, w)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=60, minLineLength=min_len, maxLineGap=8)
    if lines is None:
        return None
    lines = sorted(lines.reshape(-1, 4).astype(np.float32), key=lambda l: -np.hypot(l[2] - l[0], l[3] - l[1]))[:25]
    reach = max(12, int(0.05 * min(h, w)))
    best = None
    for x1, y1, x2, y2 in lines:
        p0 = np.array([x1, y1], np.float32)
        vec = np.array([x2 - x1, y2 - y1], np.float32)
        length = float(np.hypot(*vec))
        u = vec / length
        n = np.array([-u[1], u[0]], np.float32)
        for side in (1, -1):
            spectra = []
            for d in range(3, reach, 2):
                prof = _profile(gray, p0, u, n, side * d, length)
                if prof is None:
                    break
                spectra.append((d, *_spectrum(prof)))
            if not spectra:
                continue
            freqs = spectra[0][1]
            band = (freqs >= 1 / MAX_TICK_PX) & (freqs <= 1 / MIN_TICK_PX)
            for d, f, mag, detr in spectra:
                m = mag[band]
                if not m.size:
                    continue
                i = int(np.argmax(m))
                ratio = float(m[i] / (np.median(m) + 1e-6))
                period = 1.0 / float(f[band][i])
                if ratio < MIN_PEAK_RATIO or length / period < MIN_TICKS:
                    continue
                # Ticks must also show as a real intensity swing, not faint texture.
                if np.std(detr) < 6:
                    continue
                cand = dict(ratio=ratio, period=period, d=side * d, p0=p0, u=u, n=n, length=length)
                if best is None or ratio > best["ratio"]:
                    best = cand
    if best is None:
        return None
    # The finest periodic spacing is the millimetre; if half of it is also strongly periodic, the
    # detected period was 2 mm marks with fainter 1 mm ticks between: use the finer one.
    period = best["period"]
    prof = _profile(gray, best["p0"], best["u"], best["n"], best["d"], best["length"])
    f, mag, detr = _spectrum(prof)
    # Thin printed ticks have strong harmonics, so the largest peak can be a multiple of the tick
    # frequency. If the half frequency (twice the spacing) is nearly as strong, that is the real spacing.
    def peak(freq):
        j = int(np.argmin(np.abs(f - freq)))
        return float(mag[max(0, j - 3): j + 4].max())
    while 2 * period <= MAX_TICK_PX and peak(1.0 / (2 * period)) > 0.6 * peak(1.0 / period):
        period *= 2
    cm_px = 10 * period
    span_cm = int(min(5, max(1, np.floor((best["length"] - 2 * period) / cm_px))))
    if span_cm < 1 or best["length"] < cm_px:
        return None
    # Start on a tick: the darkest point near the line's start (ticks are printed dark).
    k = max(9, int(MAX_TICK_PX * 1.5) | 1)
    start_search = prof[k:k + int(np.ceil(period)) + 1] if len(prof) > k + period + 1 else prof[: int(period) + 1]
    t0 = (k if len(prof) > k + period + 1 else 0) + float(np.argmin(start_search))
    p1 = best["p0"] + t0 * best["u"] + best["d"] * best["n"]
    p2 = p1 + span_cm * cm_px * best["u"]
    return dict(kind="ruler", p1=p1.tolist(), p2=p2.tolist(), cm=float(span_cm), strength=round(best["ratio"], 1),
                note=f"Evenly spaced tick marks were found. The line is placed over what look like {span_cm} cm "
                     "of millimetre ticks. Check that it starts and ends on the matching marks of your ruler.")


# --------------------------------------------------------------------------- sticker
def _sticker(bgr, sticker_cm):
    if not sticker_cm or sticker_cm <= 0:
        return None
    h, w = bgr.shape[:2]
    lab = cv2.cvtColor(cv2.GaussianBlur(bgr, (5, 5), 0), cv2.COLOR_BGR2LAB)
    L = lab[..., 0].astype(np.float32)
    a = lab[..., 1].astype(np.float32) - 128
    b = lab[..., 2].astype(np.float32) - 128
    chroma = np.hypot(a, b)
    # Colours a calibration sticker has and skin / wound beds do not: bright neutral white, or a hue
    # outside the red-yellow skin and wound range (blue, green, cyan, purple-blue).
    white = (L > 200) & (chroma < 10)
    cool = ((b < -12) | (a < -12)) & (chroma > 15)
    best = None
    for cand_mask in (white, cool):
        m = cv2.morphologyEx(cand_mask.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        for c in cnts:
            area = cv2.contourArea(c)
            if area < 0.0006 * h * w or area > 0.08 * h * w:
                continue
            x, y, bw, bh = cv2.boundingRect(c)
            if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
                continue  # cut off by the frame: its size can't be read
            (cx, cy), rad = cv2.minEnclosingCircle(c)
            circ_fill = area / (np.pi * rad * rad)
            (rcx, rcy), (rw, rh), ang = cv2.minAreaRect(c)
            rect_fill = area / max(1.0, rw * rh)
            aspect = min(rw, rh) / max(rw, rh, 1)
            shape = "circle" if circ_fill > 0.86 else "square" if (rect_fill > 0.9 and aspect > 0.85) else None
            if shape is None:
                continue
            inside = np.zeros((h, w), np.uint8)
            cv2.drawContours(inside, [c], -1, 255, cv2.FILLED)
            inner = cv2.erode(inside, np.ones((5, 5), np.uint8)) > 0
            ring = (cv2.dilate(inside, np.ones((15, 15), np.uint8)) > 0) & (inside == 0)
            if not inner.any() or not ring.any():
                continue
            if np.std(L[inner]) > 14:
                continue  # printed photos, labels or textured objects, not a plain sticker
            contrast = float(np.hypot(np.median(L[inner]) - np.median(L[ring]),
                                      np.hypot(np.median(a[inner]) - np.median(a[ring]),
                                               np.median(b[inner]) - np.median(b[ring]))))
            if contrast < 25:
                continue
            score = contrast * (circ_fill if shape == "circle" else rect_fill)
            if shape == "circle":
                p1, p2 = [cx - rad, cy], [cx + rad, cy]
            else:
                t = np.deg2rad(ang)
                u = np.array([np.cos(t), np.sin(t)])
                p1, p2 = (np.array([rcx, rcy]) - u * rw / 2).tolist(), (np.array([rcx, rcy]) + u * rw / 2).tolist()
            cand = dict(kind="sticker", shape=shape, p1=p1, p2=p2, cm=float(sticker_cm), strength=round(score, 1),
                        note=f"A plain {'round' if shape == 'circle' else 'square'} sticker was found. The line spans its "
                             f"{'diameter' if shape == 'circle' else 'side'}, assumed to be {sticker_cm:g} cm. If your "
                             "sticker is a different size, choose its real size before confirming.")
            if best is None or score > best["strength"]:
                best = cand
    return best
