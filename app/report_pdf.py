"""A4 PDF rendering of a MedicalReport snapshot (reportlab).

Only values stored in the snapshot are printed. Anything missing is labelled "Not recorded" or explained.
"""
import io
import os
from datetime import datetime, timedelta
from xml.sax.saxutils import escape

from flask import current_app
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, Image, KeepTogether, NextPageTemplate,
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

from .models import SYMPTOMS

# Palette (design system)
ORANGE = colors.HexColor("#E58A52")
PEACH = colors.HexColor("#FBA17E")
APRICOT = colors.HexColor("#FFD0BA")
RUST = colors.HexColor("#C96B45")
CREAM = colors.HexColor("#F4EDE5")
SAND = colors.HexColor("#E9DED4")
INK = colors.HexColor("#49352F")
SAGE = colors.HexColor("#63978A")
MUTED = colors.HexColor("#8A7268")
ROW = colors.HexColor("#FBF7F3")

PAGE_W, PAGE_H = A4
MARGIN = 18 * mm
FRAME_W = PAGE_W - 2 * MARGIN

# ------------------------------------------------------------------ fonts


def _fonts():
    """DejaVu Sans (bundled with matplotlib) covers ², ×, – and accented names; Helvetica is the fallback."""
    if current_app.config.get("REPORT_PDF_CORE_FONTS"):
        return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"
    if "WS" in pdfmetrics.getRegisteredFontNames():
        return "WS", "WS-Bold", "WS-Italic"
    try:
        import matplotlib

        d = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
        pdfmetrics.registerFont(TTFont("WS", os.path.join(d, "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("WS-Bold", os.path.join(d, "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("WS-Italic", os.path.join(d, "DejaVuSans-Oblique.ttf")))
        from reportlab.pdfbase.pdfmetrics import registerFontFamily

        registerFontFamily("WS", normal="WS", bold="WS-Bold", italic="WS-Italic", boldItalic="WS-Bold")
        return "WS", "WS-Bold", "WS-Italic"
    except Exception:  # noqa: BLE001
        return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"


F, FB, FI = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"


def _styles():
    return {
        "body": ParagraphStyle("body", fontName=F, fontSize=9.5, leading=13.5, textColor=INK),
        "small": ParagraphStyle("small", fontName=F, fontSize=8.2, leading=11, textColor=MUTED),
        "cell": ParagraphStyle("cell", fontName=F, fontSize=8.6, leading=11.4, textColor=INK),
        "cellb": ParagraphStyle("cellb", fontName=FB, fontSize=8.6, leading=11.4, textColor=INK),
        "th": ParagraphStyle("th", fontName=FB, fontSize=8.2, leading=10.5, textColor=INK),
        "label": ParagraphStyle("label", fontName=FB, fontSize=7.6, leading=10, textColor=MUTED),
        "h2": ParagraphStyle("h2", fontName=FB, fontSize=14, leading=18, textColor=INK),
        "h3": ParagraphStyle("h3", fontName=FB, fontSize=10.5, leading=14, textColor=RUST, spaceBefore=4, spaceAfter=3),
        "na": ParagraphStyle("na", fontName=FI, fontSize=8.6, leading=11.4, textColor=MUTED),
        "note": ParagraphStyle("note", fontName=F, fontSize=8.8, leading=12.5, textColor=INK, backColor=CREAM,
                               borderColor=SAND, borderWidth=0.6, borderPadding=7, spaceBefore=6, spaceAfter=8),
        "center": ParagraphStyle("center", fontName=F, fontSize=8.2, leading=11, textColor=MUTED, alignment=TA_CENTER),
    }


S = {}

# ------------------------------------------------------------------ small helpers


def esc(v):
    return escape(str(v))


def P(text, style="cell"):
    return Paragraph(text, S[style])


def val(v, fmt=None, unit=""):
    """A recorded value, or an explicit 'Not recorded' (never a made-up default)."""
    if v is None or v == "" or v == []:
        return P("Not recorded", "na")
    if fmt:
        return P(esc(fmt.format(v)) + unit)
    return P(esc(v) + unit)


def dash(v):
    """Compact table cell: the value, or an em dash meaning 'not recorded' (explained under the table)."""
    return P("—", "na") if v is None or v == "" else P(esc(v))


def d(iso, with_time=False):
    if not iso:
        return None
    try:
        x = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return x.strftime("%d %b %Y, %H:%M") if with_time and len(iso) > 10 else x.strftime("%d %b %Y")


def yn(v):
    return "Not reported" if v is None else ("Yes" if v else "No")


def section(num, title, intro=None):
    head = Table([[P(f"{num:02d}", "h2"), P(esc(title), "h2")]], colWidths=[13 * mm, FRAME_W - 13 * mm])
    head.setStyle(TableStyle([
        ("TEXTCOLOR", (0, 0), (0, 0), ORANGE),
        ("LINEBELOW", (0, 0), (-1, 0), 1.2, PEACH),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
    ]))
    out = [CondPageBreak(70 * mm), head, Spacer(1, 4)]
    if intro:
        out += [P(intro, "small"), Spacer(1, 4)]
    return out


def kv(rows, cols=2):
    """Label / value grid. rows: list of (label, flowable)."""
    cells, line = [], []
    for label, v in rows:
        line.append([P(esc(label).upper(), "label"), v])
        if len(line) == cols:
            cells.append(line)
            line = []
    if line:
        line += [[P(""), P("")]] * (cols - len(line))
        cells.append(line)
    w = FRAME_W / cols
    data = [[Table([[c[0]], [c[1]]], colWidths=[w - 8], style=[("LEFTPADDING", (0, 0), (-1, -1), 0),
                                                               ("TOPPADDING", (0, 0), (-1, -1), 1),
                                                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]) for c in r]
            for r in cells]
    t = Table(data, colWidths=[w] * cols)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CREAM),
        ("LINEBELOW", (0, 0), (-1, -2), 0.5, SAND),
        ("BOX", (0, 0), (-1, -1), 0.6, SAND),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def grid(header, rows, widths):
    """Data table with a repeating warm header row and zebra rows."""
    data = [[P(esc(h), "th") for h in header]] + rows
    total = sum(widths)
    t = Table(data, colWidths=[w / total * FRAME_W for w in widths], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), APRICOT),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, PEACH),
        ("GRID", (0, 1), (-1, -1), 0.4, SAND),
        ("BOX", (0, 0), (-1, -1), 0.6, SAND),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), ROW))
    t.setStyle(TableStyle(style))
    return t


def photo(rel, max_w, max_h):
    """A photo scaled to fit, or a labelled placeholder if the file is gone."""
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], rel) if rel else None
    try:
        from PIL import Image as PILImage

        im = PILImage.open(path)
        im = im.convert("RGB")
        im.thumbnail((900, 900))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82)
        buf.seek(0)
        w, h = im.size
        s = min(max_w / w, max_h / h)
        img = Image(buf, width=w * s, height=h * s)
        return img
    except Exception:  # noqa: BLE001 - missing or unreadable file
        t = Table([[P("Photo file unavailable", "center")]], colWidths=[max_w], rowHeights=[max_h])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CREAM), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("BOX", (0, 0), (-1, -1), 0.5, SAND)]))
        return t


def status_p(p):
    colour = "#63978A" if p["valid"] else "#C96B45"
    txt = f'<font color="{colour}"><b>{esc(p["status_label"])}</b></font>'
    if p["reason"]:
        txt += f'<br/><font size="7.8" color="#8A7268">{esc(p["reason"])}</font>'
    return P(txt)


# ------------------------------------------------------------------ chart


def area_chart(points, width, height=72 * mm):
    """Recorded area by date (valid measurements only), one series, values labelled at first and last point."""
    dates = [datetime.fromisoformat(p["date"]) for p in points]
    t0 = dates[0]
    xs = [(x - t0).total_seconds() / 86400 for x in dates]
    ys = [p["area_cm2"] for p in points]
    dr = Drawing(width, height)
    lp = LinePlot()
    lp.x, lp.y = 34, 30
    lp.width, lp.height = width - 50, height - 48
    lp.data = [list(zip(xs, ys))]
    ln = lp.lines[0]
    ln.strokeColor, ln.strokeWidth = ORANGE, 2
    ln.symbol = makeMarker("FilledCircle", size=6, fillColor=ORANGE, strokeColor=colors.white, strokeWidth=1.2)
    span = max(xs[-1], 1)
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = -span * 0.04, span * 1.04
    ticks = xs if len(xs) <= 7 else [xs[round(i * (len(xs) - 1) / 6)] for i in range(7)]
    lp.xValueAxis.valueSteps = ticks
    lp.xValueAxis.labelTextFormat = lambda v: (t0 + timedelta(days=v)).strftime("%d %b")
    top = max(ys) * 1.2 or 1
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = 0, top
    for ax in (lp.xValueAxis, lp.yValueAxis):
        ax.labels.fontName, ax.labels.fontSize, ax.labels.fillColor = F, 7.5, MUTED
        ax.strokeColor = SAND
    lp.yValueAxis.visibleGrid, lp.yValueAxis.gridStrokeColor, lp.yValueAxis.gridStrokeWidth = 1, SAND, 0.4
    lp.yValueAxis.labelTextFormat = "%.1f"
    lp.xValueAxis.labels.dy = -4
    dr.add(lp)
    dr.add(String(2, height - 10, "Area (cm²)", fontName=FB, fontSize=7.5, fillColor=MUTED))
    sx = lambda v: lp.x + (v - lp.xValueAxis.valueMin) / (lp.xValueAxis.valueMax - lp.xValueAxis.valueMin) * lp.width  # noqa: E731
    sy = lambda v: lp.y + v / top * lp.height  # noqa: E731
    for i in {0, len(xs) - 1}:
        dr.add(String(sx(xs[i]), sy(ys[i]) + 8, f"{ys[i]:.2f}", fontName=FB, fontSize=7.5, fillColor=INK, textAnchor="middle"))
    return dr


# ------------------------------------------------------------------ page furniture


class NumberedCanvas(rl_canvas.Canvas):
    """Two-pass canvas so every footer can say 'Page X of Y'."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        n = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            if self._pageNumber > 1:
                self.setFont(F, 7.5)
                self.setFillColor(MUTED)
                self.drawRightString(PAGE_W - MARGIN, 11 * mm, f"Page {self._pageNumber} of {n}")
            super().showPage()
        super().save()


def section_names(snap):
    """Section titles in the order _story numbers them (older snapshots lack the newer sections)."""
    names = ["Patient information", "Wound information", "Photo history", "AI image analysis", "Measurement history",
             "Healing progress graph", "Initial vs latest photo comparison", "Patient-reported symptoms"]
    if "journal" in snap:
        names.append("Patient-Reported Daily Wound Journal")
    names += ["Medical history"] + (["Medicine & Treatment History"] if "med_treatment" in snap
                                    else ["Medication", "Treatment history"])
    if "demo_section" in snap:
        names.append(snap["demo_section"].get("title") or "Demo Prescription – For Demonstration Only")
    elif "demo_prescription" in snap:
        names.append("Demo Prescription")
    if "care_timeline" in snap:
        names += ["Care timeline", "Treatment and measurement observations"]
    return names + ["AI-assisted summary", "Clinician review", "Disclaimer"]


def _make_pages(snap, review):
    rep, pat, w = snap["report"], snap["patient"], snap["wound"]

    def cover(c, doc):
        c.saveState()
        c.setFillColor(CREAM)
        band = 140 * mm
        c.rect(0, band, PAGE_W, PAGE_H - band, stroke=0, fill=1)
        c.setFillColor(ORANGE)
        c.rect(0, band - 3, PAGE_W, 3, stroke=0, fill=1)
        # brand
        c.setFillColor(ORANGE)
        c.roundRect(MARGIN, PAGE_H - 34 * mm, 11 * mm, 11 * mm, 3 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont(FB, 15)
        c.drawCentredString(MARGIN + 5.5 * mm, PAGE_H - 30.2 * mm, "W")
        c.setFillColor(INK)
        c.setFont(FB, 15)
        c.drawString(MARGIN + 14 * mm, PAGE_H - 28 * mm, "WoundScan AI")
        c.setFont(F, 8.5)
        c.setFillColor(MUTED)
        c.drawString(MARGIN + 14 * mm, PAGE_H - 32.5 * mm, "AI-assisted wound monitoring")
        # title
        c.setFillColor(RUST)
        c.setFont(FB, 9)
        c.drawString(MARGIN, PAGE_H - 62 * mm, "CONFIDENTIAL PATIENT REPORT")
        c.setFillColor(INK)
        c.setFont(FB, 27)
        c.drawString(MARGIN, PAGE_H - 76 * mm, "PATIENT WOUND")
        c.drawString(MARGIN, PAGE_H - 88 * mm, "MONITORING REPORT")
        c.setFillColor(ORANGE)
        c.rect(MARGIN, PAGE_H - 96 * mm, 28 * mm, 1.6 * mm, stroke=0, fill=1)
        c.setFont(F, 10)
        c.setFillColor(MUTED)
        c.drawString(MARGIN, PAGE_H - 106 * mm, f"{w['label']} · photo history, measurements and AI-assisted analysis")
        # details card
        top, h = 175 * mm, 62 * mm
        c.setFillColor(colors.white)
        c.setStrokeColor(SAND)
        c.roundRect(MARGIN, top - h, FRAME_W, h, 4 * mm, stroke=1, fill=1)
        rows = [("Patient name", pat["name"] or "Not recorded"), ("Patient ID", pat["id"] or "Not recorded"),
                ("Wound ID", w["code"]), ("Wound location", w["location"] or "Not recorded"),
                ("Report date", d(rep["generated_at"], True)), ("Report ID", f"{rep['no']}  ·  version {rep['version']}")]
        for i, (k, v) in enumerate(rows):
            col, row = i % 2, i // 2
            x = MARGIN + 9 * mm + col * FRAME_W / 2
            y = top - 15 * mm - row * 17 * mm
            c.setFont(FB, 7.5)
            c.setFillColor(MUTED)
            c.drawString(x, y, k.upper())
            c.setFont(FB if k in ("Patient name", "Report ID") else F, 11.5)
            c.setFillColor(INK)
            c.drawString(x, y - 6 * mm, str(v)[:44])
        # status
        y = top - h - 16 * mm
        reviewed = review.get("status") == "reviewed"
        c.setFillColor(SAGE if reviewed else APRICOT)
        c.roundRect(MARGIN, y, 64 * mm, 8 * mm, 4 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white if reviewed else INK)
        c.setFont(FB, 8.5)
        c.drawCentredString(MARGIN + 32 * mm, y + 2.8 * mm, "REVIEWED BY CLINICIAN" if reviewed else "NOT YET CLINICIAN-REVIEWED")
        c.setFont(F, 8.5)
        c.setFillColor(MUTED)
        lines = ["This report was generated from data recorded in WoundScan AI. It is an AI-assisted monitoring",
                 "summary, not a diagnosis, and must be reviewed by a qualified clinician."]
        for i, t in enumerate(lines):
            c.drawString(MARGIN, y - 9 * mm - i * 4.5 * mm, t)
        # contents
        cy = y - 24 * mm
        c.setFont(FB, 8)
        c.setFillColor(RUST)
        c.drawString(MARGIN, cy, "CONTENTS")
        names = section_names(snap)
        per_col = (len(names) + 1) // 2
        step = 5.2 if per_col <= 7 else 4.6
        for i, nm in enumerate(names):
            col, row = i // per_col, i % per_col
            x, yy = MARGIN + col * FRAME_W / 2, cy - 7 * mm - row * step * mm
            c.setFont(FB, 8.5)
            c.setFillColor(ORANGE)
            c.drawString(x, yy, f"{i + 1:02d}")
            c.setFont(F, 8.5)
            c.setFillColor(INK)
            c.drawString(x + 8 * mm, yy, nm)
        c.setStrokeColor(SAND)
        c.line(MARGIN, 22 * mm, PAGE_W - MARGIN, 22 * mm)
        c.setFont(F, 7.5)
        c.drawString(MARGIN, 15 * mm, f"Generated by {rep.get('generated_by') or 'WoundScan AI'} · {d(rep['generated_at'], True)}")
        c.drawRightString(PAGE_W - MARGIN, 15 * mm, rep["no"])
        c.restoreState()

    def body(c, doc):
        c.saveState()
        c.setFillColor(ORANGE)
        c.rect(0, PAGE_H - 4, PAGE_W, 4, stroke=0, fill=1)
        c.setFont(FB, 9)
        c.setFillColor(RUST)
        c.drawString(MARGIN, PAGE_H - 13 * mm, "WoundScan AI")
        c.setFont(F, 7.8)
        c.setFillColor(MUTED)
        c.drawRightString(PAGE_W - MARGIN, PAGE_H - 13 * mm, f"Patient Wound Monitoring Report · {rep['no']} · v{rep['version']}")
        c.setStrokeColor(SAND)
        c.setLineWidth(0.6)
        c.line(MARGIN, PAGE_H - 16 * mm, PAGE_W - MARGIN, PAGE_H - 16 * mm)
        c.line(MARGIN, 15 * mm, PAGE_W - MARGIN, 15 * mm)
        c.setFont(F, 7.5)
        c.drawString(MARGIN, 11 * mm, f"{pat['name'] or ''} · {pat['id'] or ''} · {w['code']} · Confidential · AI-assisted, not a diagnosis")
        c.restoreState()

    return cover, body


# ------------------------------------------------------------------ story


def _story(snap, review):
    pat, w, photos = snap["patient"], snap["wound"], snap["photos"]
    st = [Spacer(1, 1), NextPageTemplate("body"), PageBreak()]
    n = 0

    def sec(title, intro=None):
        nonlocal n
        n += 1
        return section(n, title, intro)

    # 1. Patient
    st += sec("Patient information")
    st.append(kv([("Patient name", val(pat["name"])), ("Patient ID", val(pat["id"])),
                  ("Age", val(pat["age"], "{} years")), ("Sex", val(pat["sex"].capitalize() if pat["sex"] else None)),
                  ("Date of birth", val(d(pat["dob"]))), ("Diabetic", P("Yes" if pat["diabetic"] else "No / not recorded")),
                  ("Report date", val(d(snap["report"]["generated_at"], True))), ("Report ID", P(f"<b>{esc(snap['report']['no'])}</b> · version {snap['report']['version']}"))]))
    st.append(Spacer(1, 10))

    # 2. Wound
    st += sec("Wound information")
    c = snap["counts"]
    st.append(kv([("Wound ID", P(f"<b>{w['code']}</b>")), ("Wound", val(w["label"])),
                  ("Location", val(w["location"])), ("Wound type", val(w["etiology"])),
                  ("Onset date", val(d(w["onset_date"]))), ("Record status", val(w["status"])),
                  ("Registered", val(d(w["registered"], True))),
                  ("Photos", P(f"{c['photos']} check-in{'s' if c['photos'] != 1 else ''} ({c['images']} image{'s' if c['images'] != 1 else ''}), {c['valid']} with a valid measurement"))]))
    st.append(Spacer(1, 10))

    # 3. Photo history
    st += sec("Photo history", "Every check-in of this wound in the order the photos were taken. Notes are the patient's own words.")
    if photos:
        rows = []
        for p in photos:
            tag = " · <font color='#C96B45'><b>INITIAL</b></font>" if p["initial"] else ""
            tag += " · <font color='#C96B45'><b>LATEST</b></font>" if p["latest"] and not p["initial"] else ""
            info = (f"<b>Check-in {p['index']}</b>{tag}<br/>Taken: {esc(d(p['taken_at'], True))}<br/>"
                    f"<font color='#8A7268'>Uploaded: {esc(d(p['uploaded_at'], True) or 'Not recorded')}"
                    f"{' · ' + str(p['views']) + ' extra view(s)' if p['views'] else ''}</font>")
            notes = P(f"<i>“{esc(p['notes'])}”</i>") if p["notes"] else P("No notes", "na")
            rows.append([photo(p["image_path"], 34 * mm, 30 * mm), P(info), notes, status_p(p)])
        st.append(grid(["Photo", "Check-in", "Notes", "Analysis"], rows, [40, 52, 50, 48]))
    else:
        st.append(P("No photographs recorded for this wound.", "na"))
    st.append(Spacer(1, 10))

    # 4. AI image analysis
    st += sec("AI image analysis", "Automatic wound detection and outline (segmentation) for each check-in, the image-quality check "
              "stored at upload, and any AI image review. AI output is not clinically verified.")
    if not photos:
        st.append(P("No photographs, so no image analysis is available.", "na"))
    for p in photos:
        q = p["quality"]
        conf = f"{p['confidence'] * 100:.0f}%" if p["confidence"] is not None else None
        rows = [("Detection / segmentation", status_p(p)),
                ("Method · confidence", P(esc((p["method"] or "Not recorded").replace("_", " ")) + (f" · {conf}" if conf else ""))),
                ("Image quality", P(esc(q["title"]) + ("<br/><font size='7.8' color='#8A7268'>" + esc("; ".join(q["issues"])) + "</font>" if q["issues"] else "")) if q else P("Not recorded for this photo", "na")),
                ("Scale", P("Ruler-calibrated" if p["calibrated"] else "No ruler line (scale estimated)"))]
        if p["tissue"]:
            t = p["tissue"]
            rows.append(("Tissue (colour estimate)", P(" · ".join(f"{k.capitalize()} {v:.0f}%" for k, v in t.items() if v is not None) or "Not recorded")))
        a = p["ai"]
        if a:
            rows.append(("AI review", P(esc(a.get("summary") or a.get("patient_summary") or "No summary text")
                                        + f"<br/><font size='7.8' color='#8A7268'>Infection risk (AI): {esc(a.get('infection_risk') or 'not stated')} · "
                                          f"Stage (AI): {esc(a.get('healing_stage') or 'not stated')} · {esc(a.get('model') or '')} · {esc(d(a.get('analyzed_at')) or '')}</font>")))
            if a.get("red_flags"):
                rows.append(("AI-flagged concerns", P(esc("; ".join(a["red_flags"])))))
        else:
            rows.append(("AI review", P("No AI image review was requested for this photo.", "na")))
        block = [P(f"Check-in {p['index']} · {esc(d(p['taken_at'], True))}" + (" · Initial" if p["initial"] else " · Latest" if p["latest"] else ""), "h3"), kv(rows, cols=2), Spacer(1, 6)]
        st.append(KeepTogether(block))
    st.append(Spacer(1, 6))

    # 5. Measurement history
    st += sec("Measurement history", "Only ruler-calibrated photos with a confirmed outline are valid measurements. "
              "Other check-ins are listed with the reason; they are never counted as zero.")
    if photos:
        rows = []
        mby = {m["scan_id"]: m for m in snap["measurements"]}
        for p in photos:
            m = mby.get(p["scan_id"])
            if m:
                ch = m["change"]
                rows.append([P(esc(d(p["taken_at"]))), P(f"<b>{m['area_cm2']:.2f}</b>"),
                             P(f"{m['length_cm']:.1f} × {m['width_cm']:.1f}" if m["length_cm"] and m["width_cm"] else "Not recorded"),
                             P(f"{ch['cm2']:+.2f} cm² ({ch['pct']:+.1f}%)" if ch else "First valid measurement"),
                             P("<font color='#63978A'><b>Valid</b></font>")])
            else:
                rows.append([P(esc(d(p["taken_at"]))), P("—", "na"), P("—", "na"), P("—", "na"), status_p(p)])
        st.append(grid(["Photo date", "Area (cm²)", "Length × width (cm)", "Change vs previous valid", "Status"], rows, [26, 20, 30, 38, 46]))
    else:
        st.append(P("No measurements recorded.", "na"))
    st.append(Spacer(1, 10))

    # 6. Graph
    head = sec("Healing progress graph", "Recorded wound area by photo date, valid measurements only, in date order. "
               "Missing measurements are left out, never interpolated. The same data is shown in the app's Healing Progress page.")
    if len(snap["graph"]) >= 2:
        st.append(KeepTogether(head[1:] + [area_chart(snap["graph"], FRAME_W)]))
        if c["excluded"]:
            st.append(P(f"{c['excluded']} check-in(s) without a valid measurement are not plotted.", "small"))
    else:
        st += head + [P("Fewer than two valid measurements are recorded, so no graph can be drawn.", "note")]
    st.append(Spacer(1, 10))

    # 7. Initial vs latest
    st += sec("Initial vs latest photo comparison")
    cmp_ = snap["comparison"]
    pair = (cmp_["first"], cmp_["last"]) if cmp_ else ((photos[0], photos[-1]) if len(photos) >= 2 else None)
    if pair:
        cells, caps = [], []
        for p, label in zip(pair, ("Initial", "Latest")):
            cells.append(photo(p["image_path"], FRAME_W / 2 - 12, 70 * mm))
            area = f"{p['area_cm2']:.2f} cm²" if p["valid"] else p["status_label"]
            caps.append(P(f"<b>{label}</b> · {esc(d(p['taken_at'], True))}<br/>{esc(area)}"))
        t = Table([cells, caps], colWidths=[FRAME_W / 2] * 2)
        t.setStyle(TableStyle([("ALIGN", (0, 0), (-1, 0), "CENTER"), ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
                               ("BACKGROUND", (0, 0), (-1, -1), CREAM), ("BOX", (0, 0), (-1, -1), 0.6, SAND),
                               ("LINEAFTER", (0, 0), (0, -1), 0.6, SAND), ("TOPPADDING", (0, 0), (-1, -1), 6)]))
        st.append(t)
        if cmp_:
            st.append(P(f"Difference between the first and latest valid measurements: <b>{cmp_['diff_cm2']:+.2f} cm²</b> "
                        f"({cmp_['diff_pct']:+.1f}%) over {cmp_['days']} days. A change in recorded area is an observation; "
                        "it does not by itself establish healing or treatment effectiveness.", "note"))
        else:
            st.append(P("These photos do not both have a valid measurement, so no size difference is reported.", "note"))
    else:
        st.append(P("A comparison needs at least two photos.", "na"))
    vc = snap.get("visual_changes")  # absent in reports made before this table existed
    if vc:
        st.append(Spacer(1, 6))
        st.append(P("<b>Photo-to-photo changes</b> · each photo compared with the one before it used for tracking. "
                    "Visual changes are AI observations from the photos, not clinical findings.", "small"))
        rows = [[P(f"{x['from']} → {x['to']}"), P(esc(f"{d(x['from_date'])} → {d(x['to_date'])}")),
                 P(esc("; ".join(x["changes"]) or "—"))] for x in vc]
        st.append(grid(["Photos", "Dates", "What changed"], rows, [18, 46, 114]))
    st.append(Spacer(1, 10))

    # 8. Symptoms
    st += sec("Patient-reported symptoms", "Recorded by the patient with each photo. Unanswered questions are shown as “—” and are not treated as “No”.")
    rows = []
    for p in photos:
        s = p["symptoms"]
        if not s:
            continue
        rows.append([P(esc(d(p["taken_at"]))), dash(f"{s['pain']}/10" if s["pain"] is not None else None)] +
                    [dash(None) if s.get(k) is None else P("Yes" if s[k] else "No", "cellb" if s[k] else "cell") for k, _ in SYMPTOMS] +
                    [dash(s.get("other"))])
    if rows:
        st.append(grid(["Date", "Pain"] + [lbl for _, lbl in SYMPTOMS] + ["Other"], rows, [21, 12, 16, 16, 17, 15, 14, 27]))
        st.append(P("— = not reported. Photos with no symptoms answered are not listed.", "small"))
    else:
        st.append(P("No symptoms were reported with any photo.", "na"))
    st.append(Spacer(1, 10))

    if "journal" in snap:
        jr = snap["journal"]
        st += sec("Patient-Reported Daily Wound Journal",
                  "The patient's own daily journal entries for this wound. These are patient-reported observations, not clinical findings "
                  "or a diagnosis, and they have not been verified by a clinician. A day without an entry does not mean there were no symptoms.")
        if jr["entries"]:
            st.append(P(f"<b>Date range:</b> {esc(d(jr['first']))} – {esc(d(jr['last']))} · {jr['count']} entr{'y' if jr['count'] == 1 else 'ies'}"
                        + (f" (latest {len(jr['entries'])} shown)" if jr["count"] > len(jr["entries"]) else ""), "cell"))
            st.append(Spacer(1, 4))
            st.append(P("<br/>".join("•  " + esc(x) for x in jr["summary"]), "cell"))
            st.append(Spacer(1, 6))
            rows = [[P(esc(d(e["date"])) + (f"<br/>{esc(e['time'])}" if e["time"] else "")),
                     dash(f"{e['pain']}/10" if e["pain"] is not None else None),
                     dash("; ".join(e["reported"]) or None), dash(e["discomfort"]), dash(e["observation"]),
                     dash(", ".join(d(x) for x in e["photos"]) or None),
                     P("Recording" if e["audio"] else "Dictated" if e["voice"] else "—")] for e in jr["entries"]]
            st.append(grid(["Date", "Pain", "Reported changes", "Discomfort", "Observation", "Photos (taken)", "Voice"], rows,
                           [17, 10, 34, 14, 40, 18, 13]))
            st.append(P("— = not recorded. Photos are the patient's wound photos attached to the entry; their measurements, if any, "
                        "are in the measurement history above.", "small"))
            if jr["concerns"]:
                st.append(P("Patient concerns and questions for the clinician", "h3"))
                st.append(P("<br/>".join(f"•  <b>{esc(d(c['date']))}</b>: {esc(c['text'])}" for c in jr["concerns"]), "cell"))
        elif jr.get("withheld"):
            st.append(P("The patient chose in Settings not to include their journal in medical reports.", "na"))
        else:
            st.append(P("No journal entries have been recorded for this wound.", "na"))
        st.append(Spacer(1, 10))

    # 9. Medical history
    st += sec("Medical history")
    h = snap["history"]
    if h:
        st.append(kv([("Conditions", val(h["conditions"])), ("Allergies", val(h["allergies"])),
                      ("Other relevant history", val(h["other"])), ("Last updated", val(d(h["updated_at"], True)))]))
        st.append(P("Entered in WoundScan AI; not verified by a clinician unless confirmed in the review section.", "small"))
    else:
        st.append(P("No medical history (conditions, allergies) has been recorded.", "na"))
    st.append(Spacer(1, 10))

    if "med_treatment" in snap:  # reports generated from this version on
        st += _med_treatment_section(sec, snap["med_treatment"])
        if "demo_section" in snap:
            ds = snap["demo_section"]
            st += _demo_rx_section(sec, ds, snap) if ds.get("format") in (2, 3) else _demo_guidance_section(sec, ds)
        elif "demo_prescription" in snap:  # reports generated before the guidance section
            st += _demo_section(sec, snap["demo_prescription"])
    else:  # earlier reports keep their original layout
        # 10. Medication
        st += sec("Medication", "Verified prescriptions are recorded by a clinician account. WoundScan AI never suggests or creates medicines.")
        meds = snap["medications"]
        MED_W = [22, 14, 15, 12, 16, 17, 18, 19, 25]
        cols = ["Medicine", "Dosage", "Frequency", "Route", "Start date", "End / duration", "Status", "Prescribing doctor", "Instructions"]

        def med_rows(lst):
            return [[P(f"<b>{esc(m['name'])}</b>" + ("" if m.get("linked", True) else "<br/><font size=6.5>not linked to a wound</font>")),
                     dash(m["dosage"]), dash(m["frequency"]), dash(m.get("route")), dash(d(m["start_date"])),
                     dash(d(m["end_date"]) if m.get("end_date") else m["duration"]), dash(m.get("status")),
                     dash(m["prescriber"]), dash(m["instructions"])] for m in lst]

        st.append(P("Verified prescriptions", "h3"))
        if meds["verified"]:
            st.append(grid(cols, med_rows(meds["verified"]), MED_W))
        else:
            st.append(P("No verified medication information available.", "note"))
        if meds["patient_reported"]:
            st.append(P("Patient-reported medicines (not verified)", "h3"))
            st.append(grid(cols, med_rows(meds["patient_reported"]), MED_W))
            st.append(P("Entered by the patient; not verified by a clinician. — = not recorded.", "small"))
        st.append(Spacer(1, 10))

        # 11. Treatment
        st += sec("Treatment history", "Recorded by the patient from their care team's instructions. WoundScan AI never chooses or suggests treatments.")
        recs = snap.get("treatment_records") or []
        if "treatment_records" in snap:
            st.append(P("Treatments", "h3"))
            if recs:
                rows = [[P(f"<b>{esc(t['name'])}</b>"), P(esc(t["category"])), P(esc(d(t["start"]))),
                         dash(d(t["completed_on"]) if t["completed_on"] else (("expected " + d(t["expected_end"])) if t["expected_end"] else None)),
                         P(esc(t["status"])), dash(t["clinician"]), dash(d(t["review_date"]) if t["review_date"] else None)] for t in recs]
                st.append(grid(["Treatment", "Category", "Start", "Completed / end", "Status", "Clinician", "Review date"], rows, [30, 26, 18, 24, 16, 24, 20]))
            else:
                st.append(P("No treatment records have been saved for this wound.", "na"))
            st.append(P("Dressing changes", "h3"))
        if snap["treatments"]:
            rows = [[P(esc(d(t["date"]))), P(esc(t.get("event_label") or t["event"].capitalize())), dash(t.get("dressing_type") or t["product"]),
                     dash(t.get("performed_by")), dash(t["exudate"]), dash(f"{t['pain']}/10" if t["pain"] is not None else None),
                     dash(d(t["next_due"]) + (" (missed, confirmed)" if t.get("next_status") == "missed" else "") if t.get("next_due") else None),
                     dash("; ".join(x for x in (t.get("observations"), t["notes"]) if x) or None)] for t in snap["treatments"]]
            st.append(grid(["Date", "Event", "Dressing / product", "Changed by", "Exudate", "Pain", "Next planned", "Observations / notes"], rows,
                           [18, 22, 26, 18, 15, 11, 20, 28]))
            st.append(P("— = not recorded. A planned date without a later record is not assumed to be a missed change.", "small"))
        else:
            st.append(P("No dressing entries have been recorded.", "na"))
        st.append(Spacer(1, 10))

    if "care_timeline" in snap:
        st += sec("Care timeline", "Treatments, medicines, dressings, photos, valid measurements and reviews in date order (newest first, up to 60 events).")
        if snap["care_timeline"]:
            rows = [[P(esc(d(e["at"][:10]))), P(esc(e["category"])), P(f"<b>{esc(e['title'])}</b>" + (f"<br/>{esc(e['detail'])}" if e["detail"] else "")),
                     dash(e["status"]), P(esc(e["source"]))] for e in snap["care_timeline"]]
            st.append(grid(["Date", "Category", "Event", "Status", "Source"], rows, [20, 28, 70, 20, 26]))
        else:
            st.append(P("No events have been recorded.", "na"))
        st.append(Spacer(1, 10))
        st += sec("Treatment and measurement observations",
                  "Automated observations from saved records, not clinical conclusions. A change in measured area does not show that a treatment caused it. "
                  "Only scale-confirmed measurements are used; missing values are not estimated.")
        if snap.get("correlation"):
            for o in snap["correlation"]:
                st.append(P(f"<b>{esc(o['label'])}</b>", "cell"))
                st.append(P("<br/>".join("•  " + esc(x) for x in o["lines"]), "cell"))
                st.append(Spacer(1, 5))
        else:
            st.append(P("No treatment periods have been recorded, so there is nothing to compare.", "na"))
        st.append(Spacer(1, 10))

    # 12. Summary
    sm = snap["summary"]
    st += sec("AI-assisted summary")
    st.append(P(f"<b>Source:</b> {esc(sm['source'])}. Not a diagnosis; contains no treatment or medication advice.", "small"))
    st.append(Spacer(1, 4))
    for para in sm["paragraphs"]:
        st += [P(esc(para), "body"), Spacer(1, 5)]
    st.append(P("Missing information", "h3"))
    st.append(P("<br/>".join("•  " + esc(m) for m in snap["missing"]), "cell"))
    st.append(P("Limitations", "h3"))
    st.append(P("<br/>".join("•  " + esc(m) for m in snap["limitations"]), "cell"))
    st.append(Spacer(1, 10))

    # 13. Doctor review
    st += sec("Clinician review")
    reviewed = review.get("status") == "reviewed"
    st.append(P("Sections above were generated by WoundScan AI from recorded data. " +
                (f"This report was reviewed by a clinician on {esc(d(review.get('at'), True))}." if reviewed
                 else "This report has <b>not</b> been reviewed by a clinician and is not clinically verified."), "note"))
    line = P("<br/>______________________________________", "cell")
    st.append(kv([("Reviewing clinician", P(esc(review["name"])) if reviewed and review.get("name") else line),
                  ("Review date", P(esc(d(review.get("at"), True))) if reviewed else line),
                  ("Verification status", P("<font color='#63978A'><b>Reviewed</b></font>" if reviewed else "<font color='#C96B45'><b>Not reviewed</b></font>")),
                  ("Signature", line)]))
    st.append(Spacer(1, 6))
    st.append(kv([("Clinician comments", P(esc(review["comments"])) if reviewed and review.get("comments") else P("<br/><br/><br/>", "cell"))], cols=1))

    # 14. Disclaimer (final page)
    st += [PageBreak()] + section(n + 1, "Disclaimer")
    st.append(P(esc(snap["disclaimer"]), "body"))
    st.append(Spacer(1, 10))
    st.append(P("Accuracy: the image-analysis pipeline has been checked only against synthetic test images. It has not been "
                "validated against expert-labelled clinical photographs, and no accuracy figure is claimed for wound detection, "
                "segmentation, measurement or healing assessment.", "note"))
    st.append(P(f"Report {esc(snap['report']['no'])} · version {snap['report']['version']} · generated {esc(d(snap['report']['generated_at'], True))}. "
                "Earlier versions are kept unchanged.", "small"))
    return st


def _med_treatment_section(sec, mt):
    """Section "Medicine & Treatment History": medicines, wound treatments, dressing changes, one chronological
    timeline and a summary, each labelled with where it came from. Long tables repeat their header on every page."""
    st = sec("Medicine & Treatment History",
             "From the saved Treatment Tracker and medication records. Dosages and instructions are shown exactly as entered. "
             "WoundScan AI never suggests, prescribes or changes medicines or treatments.")
    st.append(P("<b>Source key:</b> <b>Prescribed</b> = recorded and verified by a clinician account · <b>Patient-reported</b> = entered "
                "by the patient, not verified · <b>Clinician-reviewed</b> = comments a clinician saved when reviewing a report · "
                "<b>AI-generated educational guidance</b> = " + esc(mt["ai_guidance"]), "small"))
    st.append(Spacer(1, 5))
    if mt["empty"]:
        st += [P(esc(mt["empty_message"]), "note"), Spacer(1, 10)]
        return st

    st.append(P("Summary", "h3"))
    st.append(P("<br/>".join("•  " + esc(x) for x in mt["summary"]), "cell"))
    st.append(Spacer(1, 6))

    st.append(P("A. Medication information", "h3"))
    if mt["medications"]:
        rows = [[P(f"<b>{esc(m['name'])}</b>" + (f"<br/><font size=6.8>{esc(m['category'])}</font>" if m["category"] else "")
                   + ("" if m["linked"] else "<br/><font size=6.5>not linked to a wound</font>")),
                 dash(m["dosage"]), dash(m["frequency"]),
                 dash(" – ".join(x for x in (d(m["start_date"]), d(m["end_date"]) or (m["duration"] and f"for {m['duration']}")) if x) or None),
                 P(f"<b>{esc(m['status'])}</b>"), dash(m["prescriber"]), dash(m["adherence"]),
                 dash("; ".join(x for x in (m["instructions"], m["notes"]) if x) or None),
                 P(("<font color='#63978A'><b>Prescribed</b></font>" if m["verified"] else "Patient-reported"))] for m in mt["medications"]]
        st.append(grid(["Medicine / type", "Dosage", "Frequency", "Dates", "Status", "Prescriber", "Adherence (patient-reported)",
                        "Instructions / notes", "Source"], rows, [24, 14, 15, 20, 14, 16, 17, 28, 15]))
        st.append(P("— = not recorded. Status comes from the saved dates and reason only; a medicine without dates is not assumed to be active.", "small"))
        if not any(m["verified"] for m in mt["medications"]):
            st.append(P("No verified medication information available. Every medicine above is patient-reported.", "note"))
    else:
        st.append(P("No medication records have been added.", "na"))
    st.append(Spacer(1, 6))

    st.append(P("B. Wound treatment information", "h3"))
    if mt["treatments"]:
        rows = [[P(f"<b>{esc(t['name'])}</b><br/><font size=6.8>{esc(t['type'])}</font>"), dash(t["frequency"]),
                 dash(" – ".join(x for x in (d(t["start_date"]), d(t["completed_on"]) or (t["expected_end"] and "expected " + d(t["expected_end"]))) if x)),
                 P(f"<b>{esc(t['status'])}</b>"), dash(t["clinician"]),
                 dash("; ".join(x for x in (t["instructions"], t["description"]) if x) or None), dash(t["notes"]), P(esc(t["source"]))]
                for t in mt["treatments"]]
        st.append(grid(["Treatment / type", "Frequency", "Dates", "Status", "Clinician", "Care instructions", "Notes / observations", "Source"],
                       rows, [24, 14, 22, 13, 16, 30, 24, 20]))
    else:
        st.append(P("No wound treatment records have been added for this wound.", "na"))
    st.append(Spacer(1, 4))
    st.append(P("Dressing change history", "h3"))
    if mt["dressings"]:
        rows = [[P(esc(d(x["date"]))), P(esc(x["event"])), dash(x["dressing"]), dash(x["performed_by"]), dash(x["exudate"]),
                 dash(f"{x['pain']}/10" if x["pain"] is not None else None),
                 dash(d(x["next_due"]) + (" (missed, confirmed)" if x["missed"] else "") if x["next_due"] else None),
                 dash("; ".join(y for y in (x["observations"], x["notes"]) if y) or None)] for x in mt["dressings"]]
        st.append(grid(["Date", "Event", "Dressing", "Changed by", "Exudate", "Pain", "Next planned", "Patient-reported observations"], rows,
                       [17, 20, 24, 17, 14, 10, 20, 32]))
    else:
        st.append(P("No dressing changes have been recorded for this wound.", "na"))
    st.append(Spacer(1, 4))
    if mt["recommendations"]:
        st.append(P("Clinician-reviewed recommendations", "h3"))
        st.append(P("<br/>".join(f"•  <b>{esc(d(r['date']) or '')}</b> ({esc(r['report_no'])}{', ' + esc(r['reviewer']) if r['reviewer'] else ''}): {esc(r['text'])}"
                                 for r in mt["recommendations"]), "cell"))
        st.append(Spacer(1, 4))

    st.append(P("C. Treatment timeline", "h3"))
    rows = [[dash(d(e["date"]) if e["date"] else "Date not recorded"), P(esc(e["kind"])),
             P(f"<b>{esc(e['title'])}</b>" + (f"<br/>{esc(e['detail'])}" if e["detail"] else "")), P(esc(e["source"]))]
            for e in mt["timeline"]]
    st.append(grid(["Date", "Type", "Event", "Source"], rows, [20, 22, 78, 40]))
    st.append(Spacer(1, 4))
    if mt["missing"]:
        st.append(P("D. Missing treatment information", "h3"))
        st.append(P("<br/>".join("•  " + esc(x) for x in mt["missing"]), "cell"))
    st.append(Spacer(1, 10))
    return st


DEMO_RED = colors.HexColor("#B4432F")


def _demo_section(sec, demo):
    """Section "Demo Prescription": synthetic sample data, kept apart from the real records in the section before,
    with the DEMO label on a banner and on every page the table runs across."""
    from .demo_rx import DEMO_LABEL, DEMO_NOTE, DEMO_PURPOSE

    st = sec("Demo Prescription", "Separate from the patient's medication records. Of the three kinds of medicine "
             "information in this report, only <b>clinician-prescribed (verified)</b> medicines are prescriptions; "
             "<b>patient-reported</b> medicines are what the patient entered; this section is a <b>synthetic demo</b>.")
    banner = Table([[P(f"<font color='#B4432F'><b>{esc(DEMO_LABEL)}</b></font>", "h3")],
                    [P(esc((demo or {}).get("purpose") or DEMO_PURPOSE), "cell")]], colWidths=[FRAME_W])
    banner.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.4, DEMO_RED), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FDF0EC")),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    st += [banner, Spacer(1, 6)]
    if not demo:
        st += [P("No demo prescription was added for this patient. Nothing in this report is synthetic.", "na"), Spacer(1, 10)]
        return st
    rows = [[P(f"<b>{esc(i.get('item'))}</b>"), dash(i.get("type")), dash(i.get("dose")), dash(i.get("how_often")),
             dash(i.get("duration")), dash(i.get("instructions"))] for i in demo.get("items") or []]
    st.append(grid([f"Item (fictional) – {DEMO_LABEL}", "Type", "Dose", "How often", "Duration", "Instructions"], rows,
                   [34, 18, 16, 18, 16, 30]))
    st.append(P(f"Added {esc(d(demo.get('added_on')) or 'date not recorded')} · Wound: {esc(demo.get('wound'))} · "
                f"Prescriber: {esc(demo.get('prescriber'))}. {esc(demo.get('note') or DEMO_NOTE)}", "small"))
    st.append(Spacer(1, 10))
    return st


def _demo_guidance_section(sec, demo):
    """Section "Demo Prescription – For Demonstration Only": sample, general wound-care guidance in the same styles as
    the rest of the report (section heading, the demo banner, the standard table). No medicines and no doses."""
    from .demo_rx import DEMO_LABEL, DEMO_NOTE, REPORT_DISCLAIMER, REPORT_PURPOSE, REPORT_TITLE

    st = sec(demo.get("title") or REPORT_TITLE,
             "Separate from the patient's medication and treatment records. Only <b>clinician-prescribed (verified)</b> "
             "medicines in the previous section are prescriptions; <b>patient-reported</b> entries are what the patient "
             "recorded; everything in this section is <b>sample text for demonstration</b>.")
    banner = Table([[P(f"<font color='#B4432F'><b>{esc(demo.get('disclaimer') or REPORT_DISCLAIMER)}</b></font>", "h3")],
                    [P(esc(demo.get("purpose") or REPORT_PURPOSE), "cell")]], colWidths=[FRAME_W])
    banner.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.4, DEMO_RED), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FDF0EC")),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    st += [banner, Spacer(1, 6)]
    rows = [[P(f"<b>{esc(g.get('topic'))}</b>"), P("<br/>".join(f"• {esc(x)}" for x in g.get("points") or []), "cell")]
            for g in demo.get("guidance") or []]
    st.append(grid(["Topic", "Sample guidance – demonstration only, general information"], rows, [32, 100]))
    items = demo.get("demo_items")
    if items:
        st.append(Spacer(1, 6))
        rows = [[P(f"<b>{esc(i.get('item'))}</b>"), dash(i.get("type")), dash(i.get("dose")), dash(i.get("how_often")),
                 dash(i.get("duration")), dash(i.get("instructions"))] for i in items.get("items") or []]
        st.append(grid([f"Item (fictional) – {DEMO_LABEL}", "Type", "Dose", "How often", "Duration", "Instructions"], rows,
                       [34, 18, 16, 18, 16, 30]))
        st.append(P(f"Demo prescription added {esc(d(items.get('added_on')) or 'date not recorded')} in Demo Mode · "
                    f"Wound: {esc(items.get('wound'))} · Prescriber: {esc(items.get('prescriber'))}. "
                    f"{esc(items.get('note') or DEMO_NOTE)}", "small"))
    st.append(P(f"{esc(demo.get('disclaimer') or REPORT_DISCLAIMER)} Contains no medicine names or doses. Follow only the "
                "instructions of the patient's own doctor, nurse or pharmacist.", "small"))
    st.append(Spacer(1, 10))
    return st


def _demo_rx_section(sec, demo, snap):
    """Section "Demo Prescription – For Demonstration Only", prescription-style: placeholder entries with no strength,
    dosage, frequency or duration, general instructions, and the disclaimer. Uses the report's existing styles only
    (section heading, demo banner, key/value block, standard table, h3 sub-heading, bullet text)."""
    from .demo_rx import REPORT_TITLE, RX_DISCLAIMER, RX_HEADING, RX_NOTE

    def banner(rows):
        t = Table([[r] for r in rows], colWidths=[FRAME_W])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.4, DEMO_RED), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FDF0EC")),
                               ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        return t

    gen = snap["report"].get("generated_at")
    try:
        when = datetime.fromisoformat(gen).strftime("%d %B %Y") if gen else None
    except ValueError:
        when = d(gen)
    v3 = demo.get("format") == 3  # plain prescription layout: one short demo line at the end instead of banners
    st = sec(demo.get("title") or REPORT_TITLE, demo.get("intro") if v3 else
             "Separate from the patient's medication and treatment records. Only <b>clinician-prescribed (verified)</b> "
             "medicines in the previous section are prescriptions; this section is an <b>illustrative demo</b>.")
    st += [banner([P(f"<font color='#B4432F'><b>{esc(demo.get('heading') or RX_HEADING)}</b></font>", "h3")]), Spacer(1, 6)]
    st.append(kv([("Patient name", val(snap["patient"].get("name"))), ("Wound", val(snap["wound"].get("label"))),
                  ("Date", val(when))], cols=3))
    st.append(Spacer(1, 6))
    rows = [[P(f"<b>{esc(i.get('name'))}</b>"), dash(i.get("strength")), dash(i.get("dosage")), dash(i.get("frequency")),
             dash(i.get("duration"))] for i in demo.get("items") or []]
    st.append(grid(["Medicine Name", "Strength", "Dosage", "Frequency", "Duration"], rows, [40, 15, 15, 15, 15]))
    st.append(P("General Wound-Care Instructions", "h3"))
    st.append(P("<br/>".join("•  " + esc(x) for x in demo.get("instructions") or []), "cell"))
    st.append(Spacer(1, 6))
    if v3:
        st.append(P(f"<i>{esc(demo.get('demo_note') or '')}</i>", "cell"))
        st.append(Spacer(1, 10))
        return st
    st.append(KeepTogether([banner([P(f"<font color='#B4432F'><b>{esc(demo.get('disclaimer') or RX_DISCLAIMER)}</b></font>", "h3"),
                                    P(esc(demo.get("note") or RX_NOTE), "cell")])]))  # never split across pages
    st.append(Spacer(1, 10))
    return st


def render_pdf(report):
    """Write the report's PDF under uploads/reports/ and return its path relative to the upload folder."""
    global F, FB, FI, S
    F, FB, FI = _fonts()
    S = _styles()
    snap = report.data if report.snapshot and report.snapshot != "{}" else None
    if snap is None:
        raise ValueError("Report has no snapshot")
    review = {"status": report.review_status, "name": report.reviewer_name, "comments": report.review_comments,
              "at": report.reviewed_at.isoformat(timespec="minutes") if report.reviewed_at else None}
    rel = f"reports/{report.report_no}.pdf"
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cover, body = _make_pages(snap, review)
    doc = BaseDocTemplate(path, pagesize=A4, title=f"Patient Wound Monitoring Report {report.report_no}",
                          author="WoundScan AI", subject=snap["wound"]["code"], leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=22 * mm, bottomMargin=20 * mm)
    doc.addPageTemplates([
        PageTemplate("cover", [Frame(MARGIN, 20 * mm, FRAME_W, PAGE_H - 40 * mm, id="c")], onPage=cover),
        PageTemplate("body", [Frame(MARGIN, 20 * mm, FRAME_W, PAGE_H - 42 * mm, id="b")], onPage=body),
    ])
    doc.build(_story(snap, review), canvasmaker=NumberedCanvas)
    return rel
