"""Downloadable PDF of the Daily Wound Journal "Share with my doctor" summary.

It shows the same patient-reported content as the page (summary, concerns, pain history, daily entries,
clinician review status) in the warm WoundScan AI report style. Nothing is stored and nothing is sent anywhere:
the file is built on request and returned to the signed-in patient only.
"""
import io
from datetime import datetime

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import Frame, PageTemplate, BaseDocTemplate, Spacer

from . import report_pdf as R
from .models import JOURNAL_DISCOMFORT


def _fmt(x):
    return x.strftime("%d %b %Y") if x else ""


def build_journal_pdf(patient, wound, start, end, entries, summary, concerns, clinician, series):
    R.F, R.FB, R.FI = R._fonts()
    R.S = R._styles()
    P, esc, grid, section = R.P, R.esc, R.grid, R.section
    period = f"{_fmt(start) if start else 'All entries'} – {_fmt(end)}"
    scope = wound.label if wound else "All wounds"

    def page(c, doc):
        c.saveState()
        c.setFillColor(R.ORANGE)
        c.rect(0, R.PAGE_H - 4, R.PAGE_W, 4, stroke=0, fill=1)
        c.setFont(R.FB, 9)
        c.setFillColor(R.RUST)
        c.drawString(R.MARGIN, R.PAGE_H - 13 * mm, "WoundScan AI")
        c.setFont(R.F, 7.8)
        c.setFillColor(R.MUTED)
        c.drawRightString(R.PAGE_W - R.MARGIN, R.PAGE_H - 13 * mm, "Patient-Reported Daily Wound Journal")
        c.setStrokeColor(R.SAND)
        c.setLineWidth(0.6)
        c.line(R.MARGIN, R.PAGE_H - 16 * mm, R.PAGE_W - R.MARGIN, R.PAGE_H - 16 * mm)
        c.line(R.MARGIN, 15 * mm, R.PAGE_W - R.MARGIN, 15 * mm)
        c.setFont(R.F, 7.5)
        c.drawString(R.MARGIN, 11 * mm, f"{patient.name or ''} · {scope} · Confidential · Patient-reported, not a diagnosis")
        c.drawRightString(R.PAGE_W - R.MARGIN, 11 * mm, f"Page {doc.page}")
        c.restoreState()

    st = [P("Patient-Reported Daily Wound Journal", "h2"), Spacer(1, 4),
          R.kv([("Patient", P(esc(patient.name or "Not recorded"))), ("Wound", P(esc(scope))),
                ("Period", P(esc(period))), ("Entries", P(str(len(entries)))),
                ("Downloaded", P(esc(datetime.now().strftime("%d %b %Y, %H:%M")))),
                ("Status", P("Patient-reported · not clinician-verified"))]),
          Spacer(1, 6)]

    st += section(1, "Summary")
    st.append(P("<br/>".join("•  " + esc(x) for x in summary), "cell"))
    st.append(Spacer(1, 8))

    st += section(2, "Important concerns and questions")
    if concerns:
        lines = []
        for e in concerns:
            head = f"<b>{esc(_fmt(e.entry_date))}{(' · ' + esc(e.wound.label)) if not wound else ''}</b>"
            bits = []
            if e.concerning:
                bits.append("Noted: " + esc(", ".join(e.concerning)))
            if e.concerns:
                bits.append("<i>Worry:</i> " + esc(e.concerns))
            if e.doctor_questions:
                bits.append("<i>For the doctor:</i> " + esc(e.doctor_questions))
            lines.append("•  " + head + "<br/>" + "<br/>".join(bits))
        st.append(P("<br/><br/>".join(lines), "cell"))
    else:
        st.append(P("No concerns or questions were written in this period.", "na"))
    st.append(Spacer(1, 8))

    st += section(3, "Pain history")
    pts = series.get("points") or []
    if pts:
        rows = [[P(esc(_fmt(datetime.fromisoformat(p["date"])))), P(f"{p['pain']}/10")] + ([P(esc(p["wound"]))] if not wound else [])
                for p in pts]
        st.append(grid(["Date", "Pain"] + ([] if wound else ["Wound"]), rows, [30, 15] + ([] if wound else [40])))
    else:
        st.append(P("No pain levels were recorded in this period.", "na"))
    st.append(Spacer(1, 8))

    st += section(4, "Daily entries")
    if entries:
        rows = []
        for e in entries:
            rep = "; ".join(f"{label}: {sl.lower()}" for k, label, s, sl in e.answered())
            if e.discomfort:
                rep = (rep + "; " if rep else "") + "discomfort " + JOURNAL_DISCOMFORT[e.discomfort].lower()
            when = esc(_fmt(e.entry_date)) + (f"<br/>{esc(e.entry_time)}" if e.entry_time else "")
            row = [P(when)] + ([R.dash(e.wound.label)] if not wound else []) + [
                R.dash(f"{e.pain}/10" if e.pain is not None else None), R.dash(rep or None), R.dash(e.observation),
                R.dash(", ".join(_fmt(ph.scan.taken_at) for ph in e.photos) or None),
                P("Recording" if e.audio_path else "Dictated" if e.voice_used else "—")]
            rows.append(row)
        head = ["Date"] + ([] if wound else ["Wound"]) + ["Pain", "Reported", "Observation", "Photos (taken)", "Voice"]
        widths = [17] + ([] if wound else [18]) + [10, 36, 40, 18, 13]
        st.append(grid(head, rows, widths))
        st.append(P("— = not recorded.", "small"))
    else:
        st.append(P("No journal entries in this period.", "na"))
    st.append(Spacer(1, 8))

    st += section(5, "Clinician-verified information")
    if clinician:
        st.append(P("<br/>".join(
            f"•  Report {esc(r.report_no)} reviewed by {esc(r.reviewer_name or 'a clinician')} on {esc(_fmt(r.reviewed_at))}"
            + (f": {esc(r.review_comments)}" if r.review_comments else "") for r in clinician), "cell"))
    else:
        st.append(P("No clinician review has been recorded. The journal entries above have not been checked by a clinician.", "na"))
    st.append(P("Journal entries are the patient's own observations. They are not a diagnosis, and a missing entry does not "
                "mean there were no symptoms.", "note"))

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title="Patient-Reported Daily Wound Journal", author="WoundScan AI",
                          leftMargin=R.MARGIN, rightMargin=R.MARGIN, topMargin=22 * mm, bottomMargin=20 * mm)
    doc.addPageTemplates([PageTemplate("p", [Frame(R.MARGIN, 20 * mm, R.FRAME_W, R.PAGE_H - 42 * mm, id="f")], onPage=page)])
    doc.build(st)
    return buf.getvalue()
