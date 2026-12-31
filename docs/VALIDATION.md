# WoundScan AI: accuracy and validation status

WoundScan AI is an **AI-assisted wound monitoring tool**. It is not a diagnostic device. No clinical accuracy figure is claimed.

## What has been validated

The image pipeline has been checked only against **synthetic scenes**. These are generated images with a known ground-truth wound mask and known area: five skin tones, three backgrounds, distracting objects (a dark box, red cloth, a floor, clothing) and shadows.

Run the check with:

```
python -m scripts.validate_segmentation --out docs/validation_results.md
```

Each stage is reported separately. The full output is in [validation_results.md](validation_results.md).

| Stage | Synthetic result (latest run) |
|---|---|
| Detection: wound found when present | 119/120 scenes accepted (was 117/120 before the December 2026 detection changes); 1 refused for manual correction (never silently mis-measured) |
| Detection: refuses when no wound | 15/15 no-wound scenes refused |
| Segmentation: overlap with ground truth | IoU mean 0.974 (min 0.956); 0/119 outlines extend off the skin |
| Measurement: area with a calibrated scale | Mean absolute error 4.1% (max 6.9%) |
| Healing-trend direction | 5/5 pairs: the smaller wound measured smaller |

These figures show that the pipeline works **as designed on idealised images**:
- it measures the right region at the right scale;
- it refuses rather than guessing.

They are **not** evidence of accuracy on real wounds. Synthetic wounds have sharp, high-contrast edges and even lighting, so these numbers are optimistic upper bounds.

## Real photographs checked during development

Three real photographs of one wrist abrasion (a crusted scab on pale skin under cool light) were used to debug detection. They are **not a validation set**: three photos, one wound, no expert tracing.

- Before the changes, two of the three (a clear photo, uploaded twice) were refused as "wound edge could not be identified confidently". The causes:
  - pale skin was being scored as wound evidence;
  - scab pixels contaminated the healthy-skin reference;
  - only the dark centre of the scab was used as the seed;
  - the margin trim removed real crust.
- After the changes, all three are outlined around the visible scab and accepted, with separation 0.52–0.69 against the unchanged 0.50 minimum.

## Longitudinal tracking and closure (synthetic only)

`tests/test_tracking.py` simulates one wound: an initial photo, weeks 1–3 (6.0 → 3.0 cm²) and a closure photo. The closure photo is the same limb with the wound removed, rotated 4° and rescaled 4%. The tests check the following:

- the weekly photos are classed as *detected* and then *healing*;
- the closure photo is aligned with the previous one and classed as *possible closure*, which needs clinical confirmation;
- a blurred photo, a wound that is still visible, and a wound with no earlier photo are all classed as *inconclusive*, never as closure.

None of this measures how often closure is correctly suggested on real photos.

## What has NOT been validated

- **Real clinical photographs:** there is no expert-labelled dataset. Real diffuse or pale ulcers are known to be refused or under-segmented (see the limitations below).
- **The 80–85% accuracy target:** this cannot be claimed until the clinical validation below has been done.
- **Tissue classification:** granulation, slough and necrotic shares are colour-rule estimates and have not been compared with clinician assessment.
- **AI image reviews:** these come from a general-purpose vision model via OpenRouter. They have not been validated.
- **Healing assessment:** the app reports recorded area changes only. It makes no healing or treatment-effectiveness judgement.
- **Closure suggestions:** the alignment of photos (ORB features) and the "no wound-like tissue at the previous location" check are untested on real follow-up series. A suggestion always needs confirmation by a clinician.

## Required clinical validation (before any accuracy claim)

1. **Collect the dataset.** Gather a dataset of real wound photographs with ethics approval and patient consent:
   - several wound types
   - the full range of skin tones
   - a range of devices and lighting conditions
   - a ruler in frame
2. **Label it.** Have at least two wound-care clinicians independently trace each wound and classify its tissue. Record inter-rater agreement.
3. **Evaluate each stage separately against the expert labels:**
   - detection: sensitivity and specificity
   - segmentation: IoU / Dice
   - measurement: area error against the traced area and against ruler/acetate measurement
   - trend: agreement with clinician judgement of change
4. **Report the results** with confidence intervals, broken down by skin tone and wound type, and include the failure cases.

## Built-in safeguards in the app

- Only ruler-calibrated photos with an accepted outline count as valid measurements. A failed or refused outline is never recorded as 0.
- Graphs plot valid points only and never interpolate between them.
- Reports label missing information as missing, separate patient-reported data from verified data, and mark AI output as unverified.
- The AI summary is instructed not to diagnose, prescribe or claim healing.
