# WoundScan AI: Collagen–Alginate Scaffold Wound Healing Analyzer

WoundScan AI analyses wound photographs and tracks healing progress in patients treated with collagen–alginate scaffold dressings. It segments the wound, measures its area, estimates tissue composition, compares scans over time, links the changes to each scaffold dressing cycle, and produces a printable progress report for the doctor.

> Clinical decision-support only. Measurements are estimates and do not replace clinical assessment.

## Features

| Feature | Where |
|---|---|
| AI wound detection & segmentation: U-Net (PyTorch) when trained weights exist, otherwise an OpenCV pipeline (skin-colour distance, Otsu, GrabCut, epithelial-margin trimming) | `app/analysis/segmentation.py`, `ml/` |
| Optional box-guided segmentation: drag a box around the wound on the upload page | `app/static/js/app.js` |
| Calibrated measurement: click two points on a ruler → px/cm → area, perimeter, length × width in cm | `app/analysis/measurement.py` |
| Tissue composition (granulation / slough / necrotic / epithelial) with a colour overlay | `app/analysis/measurement.py` |
| Healing progress: % area reduction, Gilman linear healing rate, 4-week reduction vs 40 % target, projected closure, trend | `app/analysis/progress.py` |
| Collagen–alginate scaffold log: date, event, product/lot, collagen:alginate ratio, size, exudate, pain, infection signs, plus the area response per scaffold cycle | `ScaffoldTreatment` model, wound page |
| Clinical alerts: deteriorating, stalled, below 4-week target, high necrosis, infection signs | dashboard & wound page |
| Doctor's progress report (print / save as PDF) and CSV export | `/wounds/<id>/report`, `/wounds/<id>/export.csv` |
| Multi-user login. Each clinician sees only their own patients. CSRF protection. Photos re-encoded to strip EXIF/GPS data. | `app/auth.py`, `app/__init__.py` |

**Stack:** Python · Flask · OpenCV · PyTorch (U-Net) · HTML/CSS/JavaScript · MySQL (SQLite for local development)

## Quick start

```bash
pip install -r requirements.txt
python -m scripts.seed_demo      # optional: demo patient with 6 weekly synthetic scans
python run.py                    # http://127.0.0.1:5000
```
Demo login: `demo@woundscan.local` / `demo12345`, or register a new account.

### Using MySQL

```bash
mysql -u root -p < database/schema.sql          # or let the app create the tables
set DATABASE_URL=mysql+pymysql://woundscan:change-me@localhost/woundscan   # PowerShell: $env:DATABASE_URL="..."
set SECRET_KEY=<long random string>
python run.py
```

## AI analysis and assistant (OpenRouter)

Credentials live in `.env` (git-ignored; `.env.example` lists the keys). With `OPENROUTER_API_KEY` set:

- **AI image assessment:** after each upload, the scan page sends the photo and the segmentation overlay to a vision model, along with the measurements and scaffold history. It shows a structured assessment: wound bed, exudate, edges, periwound skin, infection risk, healing stage, scaffold response, recommendations, red flags, and a check of whether the algorithm's outline follows the true wound edge. The latest assessment also appears in the progress report. Click **Re-run analysis** to refresh it.
- **Wound-care assistant:** a chat panel on each wound page answers questions using that wound's measurements, treatment log and latest AI assessment.
- **Privacy:** only de-identified context is sent (age, sex, diabetic status, etiology, location, measurements). Patient name and MRN are never sent.
- **Model:** set with `OPENROUTER_MODEL` (default `anthropic/claude-sonnet-5.5`). Any OpenRouter model that accepts images will work.

## Continue with Google (Firebase Authentication)

The login and register pages offer **Continue with Google**, using the Firebase web config in `.env`. The browser signs in through a Firebase popup, and the server verifies the Firebase ID token (signature, project audience and issuer, Google provider, verified email) before creating the session. A Google user whose email matches an existing account is linked to that account.

One-time setup in the [Firebase console](https://console.firebase.google.com/) for project `woundai-45ec5`:
1. **Authentication → Sign-in method → Google → Enable**, then save.
2. **Authentication → Settings → Authorized domains:** `localhost` is allowed by default. Open the app at `http://localhost:5000`, or add `127.0.0.1` and any production domain.

## Taking a good photo
1. Photograph straight-on (camera parallel to the wound), in even light, without flash glare.
2. Place a ruler or calibration sticker next to the wound, in the same plane.
3. On the upload page, drag a box around the wound, then switch to **Calibrate** and click two ruler marks a known distance apart.

## Training the U-Net

Arrange image/mask pairs (mask: wound white, background black, same file stem):
```
data/train/images/*.png   data/train/masks/*.png
data/val/images/*.png     data/val/masks/*.png
```
Public wound-segmentation sets such as the Foot Ulcer Segmentation (FUSeg) challenge data fit this layout. Then:
```bash
pip install torch
python -m ml.train --data data --epochs 60 --size 256
```
The best checkpoint (by validation Dice) is saved to `ml/weights/unet_wound.pt`. The app loads it automatically on the next start, and the dashboard shows "Segmentation engine: U-Net". Without weights, or without torch, the app falls back to OpenCV.

## Tests
```bash
pip install pytest
python -m pytest -q
```
The tests cover measurement accuracy, segmentation against synthetic wounds with known ground truth (IoU > 0.85), the healing metrics and alerts, and the full web flow, including that one clinician cannot see another clinician's patients.

## Project layout
```
app/
  __init__.py        app factory, CSRF, template filters
  models.py          User, Patient, Wound, ScaffoldTreatment, Scan
  auth.py, routes.py web routes + JSON API (/api/wounds/<id>/progress)
  analysis/          segmentation, measurement, tissue map, healing metrics
  templates/, static/
ml/                  U-Net model, dataset, training, inference
database/schema.sql  MySQL schema
scripts/             synthetic wound generator, demo seeder
tests/
```

## Limitations
- Area is measured in the image plane. Photos taken at an angle, or of wounds on curved surfaces, underestimate the true area. Use consistent positioning between visits.
- The tissue classes come from colour rules. They are meant for tracking trends, not for histological assessment, and they are sensitive to lighting and skin tone.
- The OpenCV segmenter works best when the photo is centred on the wound or a box is drawn. A U-Net trained on representative clinical images will be more robust.
- Depth and volume are not measured; that would need a depth camera or stereo images.
