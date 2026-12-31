"""Healing-progress metrics computed from a wound's scan history and scaffold log.

Metrics
  * PAR  - percentage area reduction from baseline: (A0 - A) / A0 * 100
  * Gilman linear healing rate - dA / mean perimeter / days (cm/day): edge advance
    that is comparable across wounds of different size and shape.
  * 4-week PAR - area reduction at day 28 (interpolated). >= 40-50 % at 4 weeks is
    widely used as an early predictor of eventual closure in chronic ulcers.
  * Projected closure - linear fit of area vs. time over the recent scans.
  * Per-scaffold-interval change - area change between consecutive scaffold
    applications, so the response to each dressing cycle is visible.
"""
from datetime import timedelta

import numpy as np

PAR_4WK_TARGET = 40.0


def _days(a, b):
    return (b - a).total_seconds() / 86400.0


def _interp_area(series, day):
    xs = [p["day"] for p in series]
    ys = [p["area"] for p in series]
    if not xs or day < xs[0] or day > xs[-1]:
        return None
    return float(np.interp(day, xs, ys))


def healing_summary(scans, treatments):
    # Photos the patient excluded from healing tracking never count (they are not zero, just left out).
    # Only accepted outlines with a real area count. A failed or rejected detection (stored as no area,
    # or as 0 cm² by older versions) is never a data point: it is not a closed wound.
    from .segmentation import REVIEW_METHOD

    scans = sorted([s for s in scans if (s.area_cm2 or 0) > 0 and not (getattr(s, "method", None) or "").startswith(REVIEW_METHOD)
                    and not getattr(s, "excluded_from_tracking", False)], key=lambda s: s.taken_at)
    result = {
        "n_scans": len(scans),
        "n_applications": sum(1 for t in treatments if t.event in ("application", "reapplication")),
        "series": [],
        "treatment_markers": [],
        "intervals": [],
        "alerts": [],
    }
    if not scans:
        result["trend"] = "no data"
        return result

    t0 = scans[0].taken_at
    a0 = scans[0].area_cm2 or 0.0
    series = []
    for s in scans:
        par = (a0 - s.area_cm2) / a0 * 100 if a0 > 0 else 0.0
        series.append(
            dict(
                scan_id=s.id,
                date=s.taken_at.strftime("%Y-%m-%d"),
                day=round(_days(t0, s.taken_at), 2),
                area=round(s.area_cm2, 3),
                perimeter=round(s.perimeter_cm or 0, 3),
                par=round(par, 1),
                granulation=s.granulation_pct,
                slough=s.slough_pct,
                necrotic=s.necrotic_pct,
            )
        )
    result["series"] = series
    first, last = series[0], series[-1]
    span = last["day"]
    result.update(
        baseline_area=first["area"],
        current_area=last["area"],
        baseline_date=first["date"],
        current_date=last["date"],
        days_followed=round(span, 1),
        par=last["par"],
    )

    # Gilman linear healing rate (baseline -> latest)
    mean_perim = (first["perimeter"] + last["perimeter"]) / 2
    if span > 0 and mean_perim > 0:
        result["gilman_cm_per_day"] = round((first["area"] - last["area"]) / mean_perim / span, 4)

    # Area change per week
    if span > 0:
        result["area_change_per_week"] = round((last["area"] - first["area"]) / span * 7, 3)

    # 4-week PAR
    a28 = _interp_area(series, 28)
    if a28 is not None and a0 > 0:
        par28 = (a0 - a28) / a0 * 100
        result["par_4wk"] = round(par28, 1)
        result["on_track_4wk"] = par28 >= PAR_4WK_TARGET

    # Projected closure from the most recent (up to 6) points
    recent = series[-6:]
    if len(recent) >= 3:
        x = np.array([p["day"] for p in recent])
        y = np.array([p["area"] for p in recent])
        slope, intercept = np.polyfit(x, y, 1)
        result["slope_cm2_per_day"] = round(float(slope), 4)
        if slope < 0:
            close_day = -intercept / slope
            if close_day > span:
                result["projected_closure"] = (t0 + timedelta(days=float(close_day))).strftime("%Y-%m-%d")
                result["days_to_closure"] = round(close_day - span)

    # Trend from the last interval
    if len(series) >= 2:
        prev = series[-2]["area"]
        change = (last["area"] - prev) / prev * 100 if prev > 0 else 0
        result["last_change_pct"] = round(change, 1)
        if last["area"] < 0.05:
            result["trend"] = "closed"
        elif change <= -10:
            result["trend"] = "improving"
        elif change >= 10:
            result["trend"] = "deteriorating"
        else:
            result["trend"] = "stalled"
    else:
        result["trend"] = "baseline only"

    # Scaffold treatment markers and per-interval response
    apps = sorted(
        [t for t in treatments if t.event in ("application", "reapplication")], key=lambda t: t.applied_on
    )
    for t in treatments:
        result["treatment_markers"].append(
            dict(
                day=(t.applied_on - t0.date()).days,
                date=t.applied_on.strftime("%Y-%m-%d"),
                event=t.event,
            )
        )
    for i, t in enumerate(apps):
        start_day = (t.applied_on - t0.date()).days
        end_day = (apps[i + 1].applied_on - t0.date()).days if i + 1 < len(apps) else span
        before = [p for p in series if p["day"] <= start_day + 0.99]
        during = [p for p in series if start_day < p["day"] <= end_day + 0.99]
        if before and during:
            a_start, a_end = before[-1]["area"], during[-1]["area"]
            result["intervals"].append(
                dict(
                    applied_on=t.applied_on.strftime("%Y-%m-%d"),
                    event=t.event,
                    start_area=a_start,
                    end_area=a_end,
                    change_pct=round((a_end - a_start) / a_start * 100, 1) if a_start > 0 else None,
                    days=round(during[-1]["day"] - before[-1]["day"], 1),
                )
            )

    # Clinical alerts
    alerts = result["alerts"]
    if result["trend"] == "deteriorating":
        alerts.append(("critical", f"Wound area increased {result['last_change_pct']}% since the previous scan."))
    if result["trend"] == "stalled" and span >= 14:
        alerts.append(("warning", "Area change under 10% since the previous scan; review the treatment plan."))
    if result.get("on_track_4wk") is False:
        alerts.append(("warning", f"4-week area reduction {result['par_4wk']}% is below the {PAR_4WK_TARGET:.0f}% target."))
    if last.get("necrotic") and last["necrotic"] > 20:
        alerts.append(("warning", f"Necrotic tissue estimated at {last['necrotic']}% of the wound bed; consider debridement."))
    recent_tx = [t for t in treatments if t.infection_signs]
    if recent_tx and recent_tx[-1].applied_on >= (scans[-1].taken_at.date() - timedelta(days=14)):
        alerts.append(("critical", f"Signs of infection recorded on {recent_tx[-1].applied_on:%d %b %Y}."))
    if apps:
        since = (scans[-1].taken_at.date() - apps[-1].applied_on).days
        if since > 7 and result["trend"] != "closed":
            alerts.append(("info", f"Last scaffold application was {since} days before the latest scan."))
    return result


def narrative(summary, wound):
    """Plain-language paragraph for the doctor's report."""
    if not summary.get("series"):
        return "No wound scans have been analysed yet."
    s = summary
    parts = [
        f"{wound.label} ({wound.etiology or 'unspecified etiology'}, {wound.location or 'location not recorded'}) "
        f"measured {s['baseline_area']:.2f} cm² at baseline on {s['baseline_date']} and "
        f"{s['current_area']:.2f} cm² on {s['current_date']}, "
    ]
    if s["n_scans"] > 1:
        direction = "a reduction" if s["par"] >= 0 else "an increase"
        parts.append(f"{direction} of {abs(s['par']):.1f}% over {s['days_followed']:.0f} days ({s['n_scans']} scans). ")
    else:
        parts.append("the only scan so far. ")
    if s["n_applications"]:
        parts.append(f"{s['n_applications']} collagen–alginate scaffold application(s) are recorded. ")
    if "gilman_cm_per_day" in s:
        parts.append(f"Linear healing rate (Gilman) is {s['gilman_cm_per_day'] * 10:.2f} mm/day. ")
    if "par_4wk" in s:
        verdict = "meets" if s["on_track_4wk"] else "is below"
        parts.append(f"Area reduction at 4 weeks was {s['par_4wk']:.1f}%, which {verdict} the 40% healing-trajectory target. ")
    if s.get("projected_closure"):
        parts.append(f"At the current rate, closure is projected around {s['projected_closure']}. ")
    parts.append(f"Current trend: {s['trend']}.")
    return "".join(parts)
