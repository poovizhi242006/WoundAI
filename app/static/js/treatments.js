/* Treatment Tracker: dialogs, add menu, timeline filters, treatment-healing chart and period comparison.
   The chart draws only what the server sent: sizes exist only for photos with a confirmed scale. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = iso => { if (!iso) return "—"; const d = new Date(iso + "T00:00:00"); return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }); };

  /* ---------------------------------------------------------------- dialogs */
  const defaults = new WeakMap();
  $$(".tt-dlg form").forEach(f => {
    const d = {};
    $$("input, select, textarea", f).forEach(el => { if (el.name && el.type !== "hidden") d[el.name] = el.value; });
    defaults.set(f, d);
  });
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-edit]");
    if (b) {
      const dlg = document.getElementById(b.dataset.edit);
      if (!dlg) return;
      const form = $("form", dlg);
      const base = defaults.get(form) || {};
      form.reset();
      Object.entries(base).forEach(([k, v]) => { const el = form.elements[k]; if (el && el.type !== "hidden") el.value = v; });
      ["source_kind", "source_id", "plain"].forEach(k => { if (form.elements[k]) form.elements[k].value = ""; });
      form.action = b.dataset.action;
      const t = $("[data-dlg-title]", dlg); if (t && b.dataset.title) t.textContent = b.dataset.title;
      let rec = {};
      try { rec = b.dataset.rec ? JSON.parse(b.dataset.rec) : {}; } catch (_) { rec = {}; }
      Object.entries(rec).forEach(([k, v]) => {
        if (k === "min") { $$("[data-min]", form).forEach(el => { el.min = v || ""; }); return; }
        const el = form.elements[k]; if (el) el.value = v == null ? "" : v;
      });
      if (!("min" in rec)) $$("[data-min]", form).forEach(el => { el.min = ""; });
      const menu = b.closest(".tt-menu"); if (menu) closeMenu(menu.closest("[data-menu]"));
      dlg.showModal();
      const first = $("input:not([type=hidden]), select, textarea", form); if (first) first.focus();
      return;
    }
    if (e.target.closest("[data-close]")) { e.target.closest("dialog").close(); return; }
    const mb = e.target.closest("[data-menu-btn]");
    if (mb) { const m = mb.closest("[data-menu]"); const open = mb.getAttribute("aria-expanded") === "true"; open ? closeMenu(m) : openMenu(m); return; }
    $$("[data-menu]").forEach(m => { if (!m.contains(e.target)) closeMenu(m); });
  });
  $$(".tt-dlg").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));
  /* client-side date sanity (the server checks again) */
  $$(".tt-dlg form").forEach(f => f.addEventListener("submit", e => {
    const v = n => f.elements[n] && f.elements[n].value;
    const bad = (a, b) => v(a) && v(b) && v(b) < v(a);
    let msg = "";
    if (bad("start_date", "expected_end")) msg = "The expected end date can't be before the start date.";
    else if (bad("start_date", "completed_on")) msg = "The completion date can't be before the start date.";
    else if (bad("start_date", "end_date")) msg = "The end date can't be before the start date.";
    else if (v("applied_on") && v("next_due") && v("next_due") <= v("applied_on")) msg = "The next dressing date must be after this dressing date.";
    if (msg) { e.preventDefault(); alert(msg); return; }
    const btn = $("button.primary", f); if (btn) { btn.disabled = true; btn.setAttribute("aria-busy", "true"); }
  }));
  function openMenu(m) { $(".tt-menu", m).hidden = false; $("[data-menu-btn]", m).setAttribute("aria-expanded", "true"); const f = $(".tt-menu button", m); if (f) f.focus(); }
  function closeMenu(m) { if (!m) return; $(".tt-menu", m).hidden = true; $("[data-menu-btn]", m).setAttribute("aria-expanded", "false"); }
  document.addEventListener("keydown", e => { if (e.key === "Escape") $$("[data-menu]").forEach(closeMenu); });

  /* ---------------------------------------------------------------- timeline "All" chip */
  const all = $("[data-all]");
  if (all) {
    const boxes = $$("input[name=kind]");
    all.addEventListener("change", () => { if (all.checked) boxes.forEach(b => { b.checked = false; }); });
    boxes.forEach(b => b.addEventListener("change", () => { all.checked = !boxes.some(x => x.checked); }));
  }

  /* ---------------------------------------------------------------- correlation chart */
  const dataEl = $("#corrData"), host = $("#corrChart"), detail = $("#corrDetail");
  if (dataEl && host) {
    const D = JSON.parse(dataEl.textContent);
    const NS = "http://www.w3.org/2000/svg";
    const tok = (n, f) => (window.WoundScanTheme ? WoundScanTheme.color(n, f) : f);
    const palette = () => ({ tr: tok("--accent-600", "#E58A52"), med: tok("--mint", "#63978A"), dr: tok("--accent-700", "#C96B45"),
      meas: tok("--ink", "#49352F"), photo: tok("--ink-3", "#7B665A"), rev: tok("--mint-600", "#4C7D71"), grid: tok("--line-2", "#F1E8DF"),
      axis: tok("--line", "#E9DED4"), ink: tok("--ink-2", "#67504A"), ink3: tok("--ink-3", "#7B665A"), today: tok("--accent-700", "#C96B45"),
      plan: tok("--accent-700", "#C96B45"), bg: tok("--surface", "#FFFDFB") });
    let C = palette();
    const items = [];
    const el = (tag, attrs, parent) => { const n = document.createElementNS(NS, tag); Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v)); if (parent) parent.appendChild(n); return n; };
    const day = iso => Date.parse(iso + "T00:00:00Z") / 864e5;

    function lanes(list) { // stack overlapping bars into rows
      const rows = [];
      list.forEach(it => {
        let r = rows.findIndex(end => end < it.s);
        if (r < 0) { rows.push(it.e); r = rows.length - 1; } else rows[r] = it.e;
        it.row = r;
      });
      return Math.max(rows.length, 1);
    }

    function draw() {
      C = palette();
      host.innerHTML = ""; items.length = 0;
      if (!D.range) { host.innerHTML = '<p class="muted tt-small">Nothing recorded for this wound yet.</p>'; return; }
      const W = Math.max(host.clientWidth, 320), narrow = W < 560;
      const padL = narrow ? 64 : 92, padR = 18;
      let lo = day(D.range[0]), hi = day(D.range[1]);
      if (hi - lo < 14) { const mid = (lo + hi) / 2; lo = mid - 7; hi = mid + 7; }
      const span = hi - lo; lo -= span * 0.03; hi += span * 0.03;
      const x = iso => padL + (day(iso) - lo) / (hi - lo) * (W - padL - padR);

      const trs = D.treatments.map(t => ({ ...t, s: day(t.start), e: day(t.end) })).sort((a, b) => a.s - b.s);
      const meds = D.medications.filter(m => m.start).map(m => ({ ...m, s: day(m.start), e: day(m.end || D.today) })).sort((a, b) => a.s - b.s);
      const nTr = lanes(trs), nMed = lanes(meds);
      const plotH = D.measurements.length ? 170 : 0;
      const LH = 22, gap = 12;
      let y = 14;
      const rows = {};
      if (plotH) { rows.plot = y; y += plotH + 26; }
      rows.photo = y; y += LH + gap;
      rows.tr = y; y += nTr * LH + gap;
      rows.med = y; y += nMed * LH + gap;
      rows.dr = y; y += LH + gap;
      rows.rev = y; y += LH + 6;
      const axisY = y; const H = y + 30;
      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "tt-svg" }, host);

      // date ticks
      const months = []; const d0 = new Date((lo) * 864e5), d1 = new Date(hi * 864e5);
      const stepM = Math.max(1, Math.ceil(((d1 - d0) / (864e5 * 30.4)) / (narrow ? 4 : 8)));
      if (hi - lo <= 62) {
        const step = Math.max(1, Math.round((hi - lo) / (narrow ? 4 : 8)));
        for (let t = Math.ceil(lo); t <= hi; t += step) months.push(new Date(t * 864e5).toISOString().slice(0, 10));
      } else {
        const c = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1));
        while (c <= d1) { months.push(c.toISOString().slice(0, 10)); c.setUTCMonth(c.getUTCMonth() + stepM); }
      }
      months.forEach(iso => {
        const X = x(iso);
        el("line", { x1: X, x2: X, y1: 8, y2: axisY, stroke: C.grid, "stroke-width": 1 }, svg);
        const t = el("text", { x: X, y: axisY + 18, "text-anchor": "middle", class: "tt-ax" }, svg);
        t.textContent = new Date(iso + "T00:00:00").toLocaleDateString("en-GB", hi - lo <= 62 ? { day: "2-digit", month: "short" } : { month: "short", year: "2-digit" });
      });
      el("line", { x1: padL, x2: W - padR, y1: axisY, y2: axisY, stroke: C.axis, "stroke-width": 1 }, svg);

      // lane labels
      const lab = (txt, yy) => { const t = el("text", { x: 4, y: yy + 15, class: "tt-lane" }, svg); t.textContent = txt; };
      if (plotH) lab("Area cm²", rows.plot);
      lab("Photos", rows.photo); lab("Treatments", rows.tr); lab(narrow ? "Medicines" : "Medicines", rows.med); lab("Dressings", rows.dr); lab("Reviews", rows.rev);

      // today
      const tx = x(D.today);
      el("line", { x1: tx, x2: tx, y1: 6, y2: axisY, stroke: C.today, "stroke-width": 1.5, "stroke-dasharray": "4 4" }, svg);
      const tt = el("text", { x: tx, y: 10, "text-anchor": "middle", class: "tt-ax today" }, svg); tt.textContent = "Today";

      // measurement plot (valid only)
      if (plotH) {
        const maxA = Math.max(...D.measurements.map(m => m.area)) * 1.18 || 1;
        const yv = a => rows.plot + plotH - a / maxA * plotH;
        [0, 0.5, 1].forEach(f => {
          const v = maxA * f, Y = yv(v);
          el("line", { x1: padL, x2: W - padR, y1: Y, y2: Y, stroke: C.grid }, svg);
          const t = el("text", { x: padL - 6, y: Y + 4, "text-anchor": "end", class: "tt-ax" }, svg); t.textContent = v.toFixed(v < 10 ? 1 : 0);
        });
        if (D.measurements.length > 1) {
          el("polyline", { points: D.measurements.map(m => `${x(m.date)},${yv(m.area)}`).join(" "), fill: "none", stroke: C.meas, "stroke-width": 2, "stroke-dasharray": "1 0", opacity: .55 }, svg);
        }
        D.measurements.forEach(m => {
          mark(el("circle", { cx: x(m.date), cy: yv(m.area), r: 5.5, fill: C.meas, stroke: C.bg, "stroke-width": 2 }, svg), "meas", m,
            `Valid measurement ${m.area} cm² on ${fmt(m.date)}`);
        });
      }
      // photos lane
      D.photos.forEach(p => {
        const X = x(p.date), Y = rows.photo + LH / 2;
        const n = p.measured ? el("rect", { x: X - 5, y: Y - 5, width: 10, height: 10, rx: 2, fill: C.meas }, svg)
                             : el("rect", { x: X - 5, y: Y - 5, width: 10, height: 10, rx: 2, fill: C.bg, stroke: C.photo, "stroke-width": 1.6 }, svg);
        mark(n, "photo", p, `Photo ${fmt(p.date)}${p.measured ? " · measured" : " · no confirmed scale"}`);
      });
      // treatment bars
      trs.forEach(t => {
        const X1 = x(t.start), X2 = Math.max(x(t.end), X1 + 6), Y = rows.tr + t.row * LH + 3;
        const r = el("rect", { x: X1, y: Y, width: X2 - X1, height: LH - 6, rx: 4, fill: C.tr, opacity: t.end_kind === "completed" ? 0.9 : 0.75 }, svg);
        if (t.end_kind !== "completed") r.setAttribute("stroke-dasharray", "0"), el("rect", { x: X2 - 3, y: Y, width: 3, height: LH - 6, fill: C.bg, opacity: .7 }, svg);
        mark(r, "tr", t, `Treatment ${t.name}, ${fmt(t.start)} to ${t.end_kind === "completed" ? fmt(t.end) : "ongoing"}`);
        barLabel(t.name, X1, X2, Y + 12, "tt-bar-t");
      });
      // medicine bars
      meds.forEach(m => {
        const X1 = x(m.start), X2 = Math.max(x(m.end || D.today), X1 + 6), Y = rows.med + m.row * LH + 4;
        const r = el("rect", { x: X1, y: Y, width: X2 - X1, height: LH - 8, rx: 4, fill: m.linked ? C.med : C.bg, stroke: C.med, "stroke-width": m.linked ? 0 : 1.6 }, svg);
        mark(r, "med", m, `Medicine ${m.name}, ${fmt(m.start)} to ${m.end ? fmt(m.end) : "no end date saved"}`);
        barLabel(m.name, X1, X2, Y + 11, "tt-bar-t" + (m.linked ? "" : " dark"));
      });
      if (!meds.length && D.medications.length) { const t = el("text", { x: padL + 4, y: rows.med + 15, class: "tt-ax" }, svg); t.textContent = "Medicines without a saved start date can't be placed on the axis"; }
      // dressings + planned dates
      D.plans.forEach(p => {
        const X = x(p.date), Y = rows.dr + LH / 2;
        const n = el("circle", { cx: X, cy: Y, r: 4.5, fill: p.state === "missed" ? C.plan : C.bg, stroke: C.plan, "stroke-width": 1.4, "stroke-dasharray": p.state === "missed" ? "0" : "2 2" }, svg);
        mark(n, "plan", p, `Planned dressing ${fmt(p.date)}: ${p.label}`);
      });
      D.dressings.forEach(dr => {
        const X = x(dr.date), Y = rows.dr + LH / 2;
        mark(el("path", { d: `M${X} ${Y - 7}L${X + 7} ${Y}L${X} ${Y + 7}L${X - 7} ${Y}Z`, fill: C.dr, stroke: C.bg, "stroke-width": 2 }, svg), "dr", dr, `${dr.event} ${fmt(dr.date)}`);
      });
      // reviews (treatment review dates + clinical reviews)
      D.reviews.forEach(rv => {
        const X = x(rv.date), Y = rows.rev + LH / 2;
        mark(el("path", { d: `M${X} ${Y - 7}L${X + 6} ${Y + 5}L${X - 6} ${Y + 5}Z`, fill: C.rev, stroke: C.bg, "stroke-width": 1.5 }, svg), "rev", rv, `${rv.title} ${fmt(rv.date)}`);
      });
      D.treatments.filter(t => t.review).forEach(t => {
        const X = x(t.review), Y = rows.rev + LH / 2;
        mark(el("path", { d: `M${X} ${Y - 7}L${X + 6} ${Y + 5}L${X - 6} ${Y + 5}Z`, fill: C.bg, stroke: C.rev, "stroke-width": 1.6 }, svg), "trrev", t, `Saved review date for ${t.name}: ${fmt(t.review)}`);
      });
    }

    /* label inside the bar when it fits, else just after it (or before it near the right edge) */
    function barLabel(name, X1, X2, y, cls) {
      const svg = host.querySelector("svg"), W = svg.viewBox.baseVal.width;
      let txt = name.length > 30 ? name.slice(0, 29) + "…" : name;
      const lt = el("text", { x: X1 + 7, y, class: cls }, svg);
      lt.textContent = txt; lt.style.pointerEvents = "none";
      const w = lt.getComputedTextLength();
      if (w + 14 <= X2 - X1) return;
      lt.setAttribute("class", "tt-bar-t out");
      if (X2 + 6 + w <= W - 4) lt.setAttribute("x", X2 + 6);
      else if (X1 - 6 - w >= 96) { lt.setAttribute("x", X1 - 6); lt.setAttribute("text-anchor", "end"); }
      else lt.remove();
    }

    function mark(node, kind, data, label) {
      node.setAttribute("tabindex", "0"); node.setAttribute("role", "button"); node.setAttribute("aria-label", label);
      node.classList.add("tt-mk");
      const t = document.createElementNS(NS, "title"); t.textContent = label; node.appendChild(t);
      const go = () => { $$(".tt-mk.sel", host).forEach(n => n.classList.remove("sel")); node.classList.add("sel"); show(kind, data); };
      node.addEventListener("click", go);
      node.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      items.push(node);
    }

    function obsList(p) {
      return '<ul class="tt-obs-l">' + p.observations.map(o => `<li class="o-${esc(o[0])}">${esc(o[1])}</li>`).join("") + "</ul>";
    }

    function show(kind, d) {
      let h = "";
      if (kind === "meas" || kind === "photo") {
        h = `<span class="tt-d-cat">${d.measured ? "Valid measurement" : "Wound photo"}</span><b>${fmt(d.date)}${d.unconfirmed_date ? " · date unconfirmed" : ""}</b>`;
        h += `<img src="${esc(d.img)}" alt="Wound photo from ${esc(fmt(d.date))}" loading="lazy">`;
        h += d.measured ? `<p><b>${esc(d.area)} cm²</b> · ${esc(d.length)} × ${esc(d.width)} cm<br><small>${esc(d.scale)} · from AI image analysis</small></p>`
                        : `<p>${d.outlined ? "The wound outline was found, but" : "This photo has"} no confirmed ruler or sticker scale, so it is <b>not</b> a measurement and no size is shown.</p>`;
        h += `<a class="btn small ghost" href="${esc(d.url)}">Open photo analysis</a>`;
      } else if (kind === "tr") {
        h = `<span class="tt-d-cat">Treatment · ${esc(d.category)}</span><b>${esc(d.name)}</b><p>${fmt(d.start)} – ${d.end_kind === "completed" ? fmt(d.end) : d.end_kind === "expected" ? "expected " + fmt(d.end) : "ongoing"} · ${esc(d.status)}${d.clinician ? "<br>Clinician: " + esc(d.clinician) : ""}</p>`;
        if (d.description) h += `<p>${esc(d.description)}</p>`;
        h += `<span class="pill ai">AI-assisted observations, not clinical conclusions</span>` + obsList(d.period);
      } else if (kind === "med") {
        h = `<span class="tt-d-cat">Medicine · ${esc(d.source)}</span><b>${esc(d.name)}</b><p>${[d.dosage, d.frequency, d.route].filter(Boolean).map(esc).join(" · ") || "Dose not recorded"}<br>${fmt(d.start)} – ${d.end ? fmt(d.end) : "no end date saved"}<br>${esc(d.status)}${d.linked ? "" : "<br><small>Not linked to a wound</small>"}</p>`;
      } else if (kind === "dr") {
        h = `<span class="tt-d-cat">Dressing record</span><b>${esc(d.event)} · ${fmt(d.date)}</b><p>${d.type ? esc(d.type) + "<br>" : ""}${d.by ? "Changed by " + esc(d.by) + "<br>" : ""}${d.next ? "Next planned " + fmt(d.next) : ""}</p>${d.observations ? `<p>${esc(d.observations)}</p>` : ""}${d.notes ? `<p><small>${esc(d.notes)}</small></p>` : ""}`;
      } else if (kind === "plan") {
        h = `<span class="tt-d-cat">Planned dressing date</span><b>${fmt(d.date)}</b><p>${esc(d.label)}</p>${d.state === "no-record" ? "<p><small>Not assumed missed: it may simply not have been recorded.</small></p>" : ""}`;
      } else if (kind === "rev") {
        h = `<span class="tt-d-cat">Clinical review</span><b>${esc(d.title)}</b><p>${fmt(d.date)}${d.by ? " · " + esc(d.by) : ""}</p>${d.comments ? `<p>${esc(d.comments)}</p>` : ""}`;
      } else if (kind === "trrev") {
        h = `<span class="tt-d-cat">Saved review date</span><b>${esc(d.name)}</b><p>${fmt(d.review)}${d.clinician ? " · " + esc(d.clinician) : ""}</p>`;
      }
      detail.innerHTML = h;
    }

    let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(draw, 120); });
    document.addEventListener("ws:themechange", () => draw());
    draw();
  }

  /* ---------------------------------------------------------------- period comparison */
  const pc = $("#periodCompare");
  if (pc) {
    const out = $(".tt-cmp-out", pc);
    const val = n => $(`[name=${n}]`, pc).value;
    $$("[data-preset]", pc).forEach(b => b.addEventListener("click", () => {
      const p = JSON.parse(b.dataset.preset);
      const s = new Date(p.b_start + "T00:00:00Z"), e = new Date(p.b_end + "T00:00:00Z");
      const len = Math.max(1, Math.round((e - s) / 864e5));
      const aS = new Date(s - len * 864e5), aE = new Date(s - 864e5);
      $("[name=a_start]", pc).value = aS.toISOString().slice(0, 10); $("[name=a_end]", pc).value = aE.toISOString().slice(0, 10);
      $("[name=b_start]", pc).value = p.b_start; $("[name=b_end]", pc).value = p.b_end;
    }));
    const card = (p, title) => {
      if (p.error) return `<div class="tt-cmp-card err"><b>${esc(title)}</b><p>${esc(p.error)}</p></div>`;
      const ch = p.change ? `<span class="tt-cmp-num">${p.change.cm2 > 0 ? "+" : ""}${p.change.cm2} cm² <small>(${p.change.pct > 0 ? "+" : ""}${p.change.pct}% over ${p.change.days} d)</small></span>`
                          : `<span class="tt-cmp-num muted">No change can be calculated</span>`;
      return `<div class="tt-cmp-card"><b>${esc(title)}</b><small class="muted">${fmt(p.start)} – ${fmt(p.end)}</small>${ch}
        <small>${p.photos} photo(s) · ${p.valid} valid measurement(s) · ${p.dressings} dressing record(s)</small>
        ${p.treatments.length ? `<small>Treatments: ${p.treatments.map(esc).join(", ")}</small>` : ""}${p.medications.length ? `<small>Medicines: ${p.medications.map(esc).join(", ")}</small>` : ""}
        ${obsList(p)}</div>`;
    };
    function obsList(p) { return '<ul class="tt-obs-l">' + p.observations.map(o => `<li class="o-${esc(o[0])}">${esc(o[1])}</li>`).join("") + "</ul>"; }
    $("[data-compare]", pc).addEventListener("click", async () => {
      const ask = (s, e, label) => {
        if (!s || !e) return Promise.resolve({ error: "Choose both dates." });
        if (e < s) return Promise.resolve({ error: "The end date is before the start date." });
        const q = new URLSearchParams({ wound: pc.dataset.wound, start: s, end: e, label });
        return fetch(pc.dataset.url + "?" + q, { headers: { Accept: "application/json" }, credentials: "same-origin" })
          .then(r => r.json().then(j => (r.ok ? j : { error: j.error || "Could not load this period." })))
          .catch(() => ({ error: "Couldn't reach the server. Check your connection and try again." }));
      };
      out.innerHTML = '<p class="muted tt-small" role="status">Loading saved records…</p>';
      const [a, b] = await Promise.all([ask(val("a_start"), val("a_end"), "Period A"), ask(val("b_start"), val("b_end"), "Period B")]);
      let h = `<div class="tt-cmp-grid">${card(a, "Period A")}${card(b, "Period B")}</div>`;
      if (a.change && b.change) {
        const ra = a.change.pct / Math.max(a.change.days, 1) * 7, rb = b.change.pct / Math.max(b.change.days, 1) * 7;
        h += `<p class="tt-note">Measured area changed by about ${ra.toFixed(1)}% per week in period A and ${rb.toFixed(1)}% per week in period B, based only on the first and last valid measurement in each period. ${esc(a.caveat || "")}</p>`;
      } else {
        h += `<p class="tt-note warn">A comparison needs at least two valid (scale-confirmed) measurements in <b>each</b> period. Missing measurements are not estimated or filled in.</p>`;
      }
      out.innerHTML = h;
    });
  }
})();
