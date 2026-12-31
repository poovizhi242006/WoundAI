# Segmentation validation on synthetic scenes

> Synthetic images with known ground truth. **Not clinical data. Not an accuracy claim.**

Scenes: 120 wound scenes (5 skin tones × 3 backgrounds × 4 object sets × 2 sizes, some with shadows) and 15 no-wound scenes.

## 1. Detection

- Wound scenes with an accepted outline: **119/120** (99%).
- Wound scenes refused for manual correction: 1 (off-skin).
- No-wound scenes correctly refused: **15/15**.

## 2. Segmentation (accepted outlines only)

- IoU: mean 0.974, median 0.975, min 0.956
- Dice: mean 0.987
- Outlines with any pixel off the skin/limb: 0/119

## 3. Measurement (accepted outlines, calibrated scale)

- Absolute area error: mean 4.1%, median 3.5%, max 6.9%
- Within ±10%: 119/119; within ±20%: 119/119

## 4. Healing-trend direction

- Pairs where the smaller wound measured smaller: 5/5 (pairs not measured: 0).
- This checks the direction of a size change on synthetic images only; it says nothing about clinical healing.

## By skin tone

| Tone | Accepted | Mean IoU | Mean abs. area error |
|---|---|---|---|
| light | 24/24 | 0.971 | 4.7% |
| medium | 24/24 | 0.977 | 4.0% |
| tan | 23/24 | 0.973 | 4.2% |
| brown | 24/24 | 0.973 | 3.6% |
| dark | 24/24 | 0.974 | 3.9% |

## By scene objects

| Objects | Accepted | Mean IoU | Off-skin outlines |
|---|---|---|---|
| brown-floor+clothing | 30/30 | 0.973 | 0 |
| dark-box | 30/30 | 0.974 | 0 |
| none | 30/30 | 0.972 | 0 |
| red-cloth | 29/30 | 0.975 | 0 |

