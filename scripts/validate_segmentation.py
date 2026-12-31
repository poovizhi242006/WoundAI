"""Validate the wound detection / segmentation / measurement pipeline on synthetic scenes with known ground truth.

    python -m scripts.validate_segmentation            # prints a Markdown report
    python -m scripts.validate_segmentation --out docs/validation_results.md

IMPORTANT: synthetic scenes are NOT clinical photographs. These numbers show the pipeline behaves as designed
on controlled images (correct region, correct scale, refusal when unsure). They are not evidence of clinical
accuracy and must not be quoted as such. Clinical validation needs expert-labelled wound photographs.

Each stage is reported separately:
  1. Detection     - did the pipeline find a wound when there is one, and refuse when there is none?
  2. Segmentation  - overlap (IoU / Dice) of the accepted outline with the ground-truth mask; pixels off the skin.
  3. Measurement   - area error of accepted outlines against the known area (calibrated scale).
  4. Healing trend - direction of change between two scenes of known, different areas.
"""
import argparse
import itertools
import os
import sys
from statistics import mean, median

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.analysis.measurement import measure  # noqa: E402
from app.analysis.segmentation import WoundSegmenter  # noqa: E402
from tests.scenes import scene  # noqa: E402

PPC = 60.0
TONES = ["light", "medium", "tan", "brown", "dark"]
BACKGROUNDS = {"black": (18, 18, 20), "grey": (120, 120, 118), "beige-wall": (170, 200, 215)}
OBJECTS = [(), ("dark-box",), ("red-cloth",), ("brown-floor", "clothing")]
AREAS = [2.0, 6.0]


def _iou(a, b):
    a, b = a > 0, b > 0
    union = np.logical_or(a, b).sum()
    return np.logical_and(a, b).sum() / union if union else 0.0


def _dice(a, b):
    a, b = a > 0, b > 0
    s = a.sum() + b.sum()
    return 2 * np.logical_and(a, b).sum() / s if s else 0.0


def _no_wound(img, gt):
    """The same scene with the wound painted over by surrounding skin colour (a negative case)."""
    ring = cv2.dilate(gt, np.ones((41, 41), np.uint8)) & ~cv2.dilate(gt, np.ones((15, 15), np.uint8))
    colour = img[ring > 0].mean(axis=0)
    out = img.copy()
    out[cv2.dilate(gt, np.ones((15, 15), np.uint8)) > 0] = colour
    return cv2.GaussianBlur(out, (5, 5), 0)


def run():
    seg = WoundSegmenter(None)
    rows, negatives = [], []
    seed = 10
    for tone, (bg_name, bg), objs, area in itertools.product(TONES, BACKGROUNDS.items(), OBJECTS, AREAS):
        seed += 1
        img, gt, limb = scene(tone=tone, background=bg, area=area, seed=seed, objects=objs, shadow=seed % 3 == 0)
        mask, method, conf, reason = seg.segment_detailed(img)
        accepted = not method.startswith("needs-review") and np.count_nonzero(mask) > 0
        r = dict(tone=tone, bg=bg_name, objects="+".join(objs) or "none", area=area, accepted=accepted,
                 reason=reason, conf=conf)
        if accepted:
            m = measure(mask, PPC)
            r.update(iou=_iou(mask, gt), dice=_dice(mask, gt), area_err=(m["area_cm2"] - area) / area * 100,
                     off_skin=int(np.count_nonzero((mask > 0) & (limb == 0))))
        rows.append(r)
        if area == AREAS[0] and objs == ():  # one negative case per tone/background
            nmask, nmethod, _, nreason = seg.segment_detailed(_no_wound(img, gt))
            negatives.append(dict(tone=tone, bg=bg_name, refused=nmethod.startswith("needs-review") or not np.count_nonzero(nmask),
                                  reason=nreason))

    # Healing trend direction on pairs of known areas (same tone/background, area shrinks)
    trend = []
    for i, tone in enumerate(TONES):
        a_img, _, _ = scene(tone=tone, area=6.0, seed=500 + i)
        b_img, _, _ = scene(tone=tone, area=3.5, seed=600 + i)
        ma, mb = seg.segment(a_img)[0], seg.segment(b_img)[0]
        if np.count_nonzero(ma) and np.count_nonzero(mb):
            trend.append(measure(mb, PPC)["area_cm2"] < measure(ma, PPC)["area_cm2"])
        else:
            trend.append(None)
    return rows, negatives, trend


def report(rows, negatives, trend):
    acc = [r for r in rows if r["accepted"]]
    out = ["# Segmentation validation on synthetic scenes", "",
           "> Synthetic images with known ground truth. **Not clinical data. Not an accuracy claim.**", "",
           f"Scenes: {len(rows)} wound scenes ({len(TONES)} skin tones × {len(BACKGROUNDS)} backgrounds × "
           f"{len(OBJECTS)} object sets × {len(AREAS)} sizes, some with shadows) and {len(negatives)} no-wound scenes.", ""]
    out += ["## 1. Detection", "",
            f"- Wound scenes with an accepted outline: **{len(acc)}/{len(rows)}** ({len(acc) / len(rows) * 100:.0f}%).",
            f"- Wound scenes refused for manual correction: {len(rows) - len(acc)} "
            f"({', '.join(sorted({str(r['reason']) for r in rows if not r['accepted']})) or 'none'}).",
            f"- No-wound scenes correctly refused: **{sum(n['refused'] for n in negatives)}/{len(negatives)}**.", ""]
    if acc:
        ious = [r["iou"] for r in acc]
        errs = [abs(r["area_err"]) for r in acc]
        out += ["## 2. Segmentation (accepted outlines only)", "",
                f"- IoU: mean {mean(ious):.3f}, median {median(ious):.3f}, min {min(ious):.3f}",
                f"- Dice: mean {mean(r['dice'] for r in acc):.3f}",
                f"- Outlines with any pixel off the skin/limb: {sum(1 for r in acc if r['off_skin'] > 0)}/{len(acc)}", "",
                "## 3. Measurement (accepted outlines, calibrated scale)", "",
                f"- Absolute area error: mean {mean(errs):.1f}%, median {median(errs):.1f}%, max {max(errs):.1f}%",
                f"- Within ±10%: {sum(1 for e in errs if e <= 10)}/{len(errs)}; within ±20%: {sum(1 for e in errs if e <= 20)}/{len(errs)}", ""]
    ok = [t for t in trend if t is not None]
    out += ["## 4. Healing-trend direction", "",
            f"- Pairs where the smaller wound measured smaller: {sum(ok)}/{len(ok)} (pairs not measured: {trend.count(None)}).",
            "- This checks the direction of a size change on synthetic images only; it says nothing about clinical healing.", ""]
    out += ["## By skin tone", "", "| Tone | Accepted | Mean IoU | Mean abs. area error |", "|---|---|---|---|"]
    for tone in TONES:
        tr = [r for r in rows if r["tone"] == tone]
        ta = [r for r in tr if r["accepted"]]
        out.append(f"| {tone} | {len(ta)}/{len(tr)} | {mean(r['iou'] for r in ta):.3f} | {mean(abs(r['area_err']) for r in ta):.1f}% |"
                   if ta else f"| {tone} | 0/{len(tr)} | – | – |")
    out += ["", "## By scene objects", "", "| Objects | Accepted | Mean IoU | Off-skin outlines |", "|---|---|---|---|"]
    for objs in sorted({r["objects"] for r in rows}):
        tr = [r for r in rows if r["objects"] == objs]
        ta = [r for r in tr if r["accepted"]]
        out.append(f"| {objs} | {len(ta)}/{len(tr)} | {mean(r['iou'] for r in ta):.3f} | {sum(1 for r in ta if r['off_skin'] > 0)} |"
                   if ta else f"| {objs} | 0/{len(tr)} | – | – |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    text = report(*run())
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
