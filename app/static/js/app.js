/* WoundScan AI front-end: progress chart, photo ROI/calibration editor, small form helpers. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";

  function svgEl(tag, attrs, parent) {
    const el = document.createElementNS(NS, tag);
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(el);
    return el;
  }

  function niceStep(range, target) {
    const raw = range / Math.max(1, target);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const n = raw / mag;
    return (n >= 5 ? 10 : n >= 2 ? 5 : n >= 1 ? 2 : 1) * mag;
  }

  /* Single-series line chart: wound area (cm²) vs. days since baseline,
     with dashed markers at scaffold dressing events and a hover crosshair. */
  function areaChart(container, summary, opts) {
    opts = opts || {};
    const pts = summary.series || [];
    if (!container || !pts.length) return;
    // opts.dateAxis: label the x axis with calendar dates (day 0 = summary.baseline_date) instead of day numbers
    const base = opts.dateAxis && summary.baseline_date ? new Date(summary.baseline_date + "T00:00:00Z") : null;
    const fmtDay = d => {
      if (!base) return String(d);
      const t = new Date(base.getTime() + d * 864e5);
      return t.toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });
    };
    const fmtDate = s => new Date(s + "T00:00:00Z").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
    const markers = summary.treatment_markers || [];
    const W = 720, H = 300, m = { l: 52, r: 56, t: 22, b: 42 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;

    const days = pts.map(p => p.day).concat(markers.map(k => k.day));
    let x0 = Math.min(0, ...days), x1 = Math.max(1, ...days);
    if (x1 - x0 < 7) x1 = x0 + 7;
    const yMax = Math.max(...pts.map(p => p.area)) * 1.15 || 1;
    const yStep = niceStep(yMax, 5), yTop = Math.ceil(yMax / yStep) * yStep;
    const xStep = niceStep(x1 - x0, 7);
    const sx = d => m.l + ((d - x0) / (x1 - x0)) * iw;
    const sy = v => m.t + ih - (v / yTop) * ih;

    container.innerHTML = "";
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": `Wound area from ${pts[0].area} to ${pts[pts.length - 1].area} square centimetres over ${pts[pts.length - 1].day} days` }, container);
    const defs = svgEl("defs", {}, svg);
    const grad = svgEl("linearGradient", { id: "areaGrad", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
    svgEl("stop", { offset: "0%", "stop-color": "#FBA17E", "stop-opacity": .32 }, grad);
    svgEl("stop", { offset: "100%", "stop-color": "#FFD0BA", "stop-opacity": 0 }, grad);

    // grid + y axis
    const grid = svgEl("g", { class: "grid" }, svg), axis = svgEl("g", { class: "axis" }, svg);
    for (let v = 0; v <= yTop + 1e-9; v += yStep) {
      svgEl("line", { x1: m.l, x2: m.l + iw, y1: sy(v), y2: sy(v) }, grid);
      svgEl("text", { x: m.l - 8, y: sy(v) + 4, "text-anchor": "end" }, axis).textContent = +v.toFixed(2);
    }
    for (let d = Math.ceil(x0 / xStep) * xStep; d <= x1 + 1e-9; d += xStep) {
      svgEl("text", { x: sx(d), y: m.t + ih + 18, "text-anchor": "middle" }, axis).textContent = fmtDay(d);
    }
    svgEl("line", { class: "baseline", x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih }, svg);
    svgEl("text", { class: "axis-title", x: m.l + iw / 2, y: H - 4, "text-anchor": "middle" }, svg).textContent = base ? "Measurement date" : "Days since baseline";
    svgEl("text", { class: "axis-title", x: 12, y: m.t + ih / 2, transform: `rotate(-90 12 ${m.t + ih / 2})`, "text-anchor": "middle" }, svg).textContent = "Area (cm²)";

    // scaffold markers
    const mg = svgEl("g", { class: "marker" }, svg);
    const shortName = { application: "Applied", reapplication: "Re-applied", removal: "Removed" };
    let lastLabelX = -Infinity;
    markers.forEach(k => {
      const x = sx(k.day);
      const g = svgEl("g", {}, mg);
      svgEl("line", { x1: x, x2: x, y1: m.t, y2: m.t + ih }, g);
      svgEl("title", {}, g).textContent = `Scaffold ${k.event} · ${k.date}`;
      if (x - lastLabelX > 56) {
        svgEl("text", { x: x + 3, y: m.t - 6 }, g).textContent = shortName[k.event] || k.event;
        lastLabelX = x;
      }
    });

    // series
    const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p.day).toFixed(1)},${sy(p.area).toFixed(1)}`).join("");
    if (pts.length > 1) {
      svgEl("path", { class: "area-fill", d: `${d}L${sx(pts[pts.length - 1].day)},${sy(0)}L${sx(pts[0].day)},${sy(0)}Z` }, svg);
    }
    svgEl("path", { class: "series", d }, svg);
    const dots = pts.map(p => svgEl("circle", { class: "pt", cx: sx(p.day), cy: sy(p.area), r: 4.5 }, svg));

    // direct label on the latest value only
    const last = pts[pts.length - 1];
    svgEl("text", { class: "direct-label", x: sx(last.day) + 8, y: sy(last.area) + 4 }, svg).textContent = `${last.area.toFixed(2)} cm²`;

    if (opts.print) return;

    // hover layer: crosshair + tooltip snapped to nearest scan
    const cross = svgEl("line", { class: "crosshair", y1: m.t, y2: m.t + ih, visibility: "hidden" }, svg);
    const hit = svgEl("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, svg);
    const tip = document.createElement("div");
    tip.className = "chart-tip"; tip.hidden = true; container.appendChild(tip);

    function show(evt) {
      const r = svg.getBoundingClientRect();
      const vx = ((evt.clientX - r.left) / r.width) * W;
      let best = 0;
      pts.forEach((p, i) => { if (Math.abs(sx(p.day) - vx) < Math.abs(sx(pts[best].day) - vx)) best = i; });
      const p = pts[best];
      cross.setAttribute("x1", sx(p.day)); cross.setAttribute("x2", sx(p.day));
      cross.setAttribute("visibility", "visible");
      dots.forEach((c, i) => c.setAttribute("r", i === best ? 6.5 : 4.5));
      tip.innerHTML = base
        ? `${fmtDate(p.date)}<br>Recorded area <b>${p.area.toFixed(2)} cm²</b>` +
          (!best ? "<br>First calibrated measurement" : `<br>${Math.abs(p.par).toFixed(1)}% ${p.par >= 0 ? "smaller" : "larger"} than first`)
        : `${p.date} · day ${Math.round(p.day)}<br>Area <b>${p.area.toFixed(2)} cm²</b>` +
          (!best ? "<br>Baseline" : p.cmp === false ? "<br><i>Estimated scale (no ruler)</i>" : `<br>Reduction <b>${p.par.toFixed(1)}%</b>`);
      tip.style.left = `${(sx(p.day) / W) * r.width}px`;
      tip.style.top = `${(sy(p.area) / H) * r.height}px`;
      tip.hidden = false;
    }
    function hide() { cross.setAttribute("visibility", "hidden"); tip.hidden = true; dots.forEach(c => c.setAttribute("r", 4.5)); }
    hit.addEventListener("pointermove", show);
    hit.addEventListener("pointerdown", show);
    hit.addEventListener("pointerleave", hide);
    dots.forEach((c, i) => c.addEventListener("click", () => {
      if (pts[i].scan_id) window.location.href = `/scans/${pts[i].scan_id}`;
    }));
  }

  /* Upload page: up to 5 photos per check-in. Each photo keeps its own wound box and ruler marks.
     The first photo is the main (measured) one; the others are extra views that cross-check it. */
  function scanEditor() {
    const MAX = 1;  // one photo per check-in
    const form = document.getElementById("scanForm");
    const input = document.getElementById("imageInput");
    const drop = document.getElementById("dropzone");
    const stage = document.getElementById("stage") || drop;
    const canvas = document.getElementById("canvas");
    const ctx = canvas.getContext("2d");
    const ppcInput = document.getElementById("ppc");
    const calCm = document.getElementById("calCm");
    const calStatus = document.getElementById("calStatus");
    const roiStatus = document.getElementById("roiStatus");
    const thumbs = document.getElementById("thumbs");
    const pickBtn = document.getElementById("pickBtn");
    const changeBtn = document.getElementById("changeBtn");
    const countEl = document.getElementById("photoCount");
    const marksField = document.getElementById("photoMarks");
    const rulerBar = document.getElementById("rulerBar");
    const qPanel = document.getElementById("qualityPanel");
    const refPanel = document.getElementById("refPanel");
    const takenInput = document.getElementById("takenAt");
    const takenNote = document.getElementById("takenNote");
    const takenDefault = takenInput ? takenInput.value : "";
    let takenTouched = false;
    if (takenInput) takenInput.addEventListener("input", () => { takenTouched = true; if (takenNote) takenNote.textContent = ""; });
    let lastCm = 1;
    const calFlag = document.getElementById("calibrated");
    const initialCalText = calStatus ? calStatus.textContent : "";
    const initialRoiText = roiStatus ? roiStatus.textContent : "";
    const lazyEls = ["tools", "hint", "calRow", "calStatus", "roiStatus"]
      .map(id => document.getElementById(id)).filter(el => el && el.hidden);
    let photos = [], cur = -1, mode = "roi", dragging = false, replaceAt = -1;

    // A separate picker for "Change photo" so the main input only ever adds photos.
    const replaceInput = document.createElement("input");
    replaceInput.type = "file"; replaceInput.accept = "image/*"; replaceInput.hidden = true;
    document.body.appendChild(replaceInput);

    const P = () => photos[cur];

    function setMode(m) {
      mode = m;
      document.querySelectorAll(".seg-btn[data-mode]").forEach(b => {
        const on = b.dataset.mode === m;
        b.classList.toggle("active", on); b.setAttribute("aria-pressed", on);
      });
      if (rulerBar) rulerBar.hidden = !(m === "cal" && photos.length);
      canvas.style.cursor = "crosshair";
    }
    document.querySelectorAll(".seg-btn[data-mode]").forEach(b => b.addEventListener("click", () => setMode(b.dataset.mode)));

    function readImage(file) {
      return new Promise((resolve, reject) => {
        if (!file || !file.type.startsWith("image/")) return reject(new Error("not an image"));
        const url = URL.createObjectURL(file);
        const im = new Image();
        im.onload = () => {
          const photo = { file, url, img: im, scale: Math.min(1, 1600 / Math.max(im.naturalWidth, im.naturalHeight)),
                          roi: null, cal: [], ppc: null, calibrated: false, cm: lastCm, q: null, qAck: false, qOverride: false,
                          ref: null, scaleSource: null };
          runQuality(photo);
          runReference(photo);
          resolve(photo);
        };
        im.onerror = () => reject(new Error("unreadable"));
        im.src = url;
      });
    }

    function flashMsg(text) {
      if (!countEl) return;
      countEl.hidden = false; countEl.textContent = text;
      clearTimeout(flashMsg.t); flashMsg.t = setTimeout(refreshUI, 3500);
    }

    /* Capture date stored inside the photo file (EXIF DateTimeOriginal). Read in the browser because the
       stored copy is re-encoded without metadata. Only fills the date field if the user hasn't edited it. */
    async function exifDate(file) {
      try {
        const v = new DataView(await file.slice(0, 256 * 1024).arrayBuffer());
        if (v.getUint16(0) !== 0xFFD8) return null;
        let o = 2;
        while (o + 10 < v.byteLength) {
          const marker = v.getUint16(o), len = v.getUint16(o + 2);
          if ((marker & 0xFF00) !== 0xFF00) return null;
          if (marker === 0xFFE1 && v.getUint32(o + 4) === 0x45786966) {
            const t = o + 10, le = v.getUint16(t) === 0x4949;
            const u16 = x => v.getUint16(x, le), u32 = x => v.getUint32(x, le);
            const ifd = off => { const n = u16(t + off), out = {}; for (let i = 0; i < n; i++) { const e = t + off + 2 + i * 12; out[u16(e)] = { count: u32(e + 4), val: u32(e + 8), at: e + 8 }; } return out; };
            const str = en => { const at = en.count > 4 ? t + en.val : en.at; let r = ""; for (let i = 0; i < en.count - 1; i++) r += String.fromCharCode(v.getUint8(at + i)); return r; };
            const ifd0 = ifd(u32(t + 4));
            let dt = null;
            if (ifd0[0x8769]) { const ex = ifd(ifd0[0x8769].val); dt = ex[0x9003] ? str(ex[0x9003]) : ex[0x9004] ? str(ex[0x9004]) : null; }
            if (!dt && ifd0[0x0132]) dt = str(ifd0[0x0132]);
            const m = dt && dt.match(/^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2})/);
            return m && m[1] !== "0000" ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}` : null;
          }
          o += 2 + len;
        }
      } catch (e) { /* unreadable metadata: no date */ }
      return null;
    }
    async function fillTakenFrom(file) {
      if (!takenInput || takenTouched) return;
      const d = await exifDate(file);
      const fmt = x => new Date(x).toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true });
      if (d && Date.parse(d) <= Date.now() + 5 * 60e3) {
        takenInput.value = d;
        takenInput.dispatchEvent(new Event("ws-sync"));
        if (takenNote) takenNote.textContent = `Filled in from the photo file (taken ${fmt(d)}). Change it if that's wrong.`;
      } else {
        takenInput.value = takenDefault;
        takenInput.dispatchEvent(new Event("ws-sync"));
        if (takenNote) takenNote.textContent = "This photo file has no stored capture date. If it's an older photo, enter the day it was actually taken.";
      }
    }

    async function addFiles(files) {
      // One photo per check-in: a new photo (e.g. dropped on the page) replaces the current one.
      if (photos.length >= MAX && files.length) { replaceFile(cur >= 0 ? cur : 0, files[0]); return; }
      let skipped = 0, bad = 0;
      for (const f of files) {
        if (photos.length >= MAX) { skipped++; continue; }
        try { photos.push(await readImage(f)); } catch (e) { bad++; }
      }
      if (photos.length) select(photos.length - 1);
      if (photos.length) fillTakenFrom(photos[0].file);
      refreshUI();
      if (bad) flashMsg(bad === 1 ? "One file couldn't be opened. Use a JPG or PNG photo." : `${bad} files couldn't be opened.`);
      else if (skipped) flashMsg("Only one photo is used per check-in, so the first one was kept."); 
    }

    async function replaceFile(i, file) {
      try {
        const p = await readImage(file);
        URL.revokeObjectURL(photos[i].url);
        photos[i] = p; select(i); refreshUI();
      } catch (e) { flashMsg("That file couldn't be opened. Use a JPG or PNG photo."); }
    }

    /* ---- Smart Photo Quality Check ---------------------------------------- */
    const Q_ICON = { good: "✓", warn: "!", poor: "✕", pending: "…" };
    const Q_WORD = { good: "Good", warn: "Needs improvement", poor: "Poor", pending: "Pending" };

    async function runQuality(photo) {
      if (!qPanel) return;
      photo.q = { state: "loading" };
      const fd = new FormData();
      fd.append("image", photo.file, photo.file.name || "photo.jpg");
      try {
        const r = await fetch(qPanel.dataset.url, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrf() } });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || `Quality check failed (${r.status})`);
        photo.q = { state: "done", data };
      } catch (e) {
        photo.q = { state: "error", msg: e.message };
      }
      if (photos.indexOf(photo) >= 0) { renderThumbs(); if (P() === photo) renderQuality(); }
    }

    /* ---- Ruler / calibration-sticker detection: a suggestion the user must confirm ------------------ */
    async function runReference(photo) {
      if (!refPanel) return;
      photo.ref = { state: "loading" };
      const fd = new FormData();
      fd.append("image", photo.file, photo.file.name || "photo.jpg");
      try {
        const r = await fetch(refPanel.dataset.url, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrf() } });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || `Detection failed (${r.status})`);
        photo.ref = { state: data.found ? "found" : "none", data };
      } catch (e) {
        photo.ref = { state: "error", msg: e.message };
      }
      if (P() === photo) { renderRef(); draw(); }
    }

    function applyRef(adjust) {
      const p = P();
      if (!p || !p.ref || !p.ref.data) return;
      const d = p.ref.data;
      p.cal = [{ x: d.p1[0] * p.scale, y: d.p1[1] * p.scale }, { x: d.p2[0] * p.scale, y: d.p2[1] * p.scale }];
      p.cm = d.cm; lastCm = d.cm;
      p.scaleSource = `detected-${d.kind}`;
      p.ref.applied = true;
      updateCal(); syncChips();
      if (adjust) setMode("cal");
      renderRef(); draw(); refreshUI();
    }

    function renderRef() {
      if (!refPanel) return;
      const p = P();
      refPanel.innerHTML = "";
      refPanel.className = "ref-panel";
      if (!p || !p.ref) { refPanel.hidden = true; return; }
      refPanel.hidden = false;
      const r = p.ref;
      if (r.state === "loading") { refPanel.append(el("p", null, "Looking for a ruler or calibration sticker…")); return; }
      if (r.state === "error") { refPanel.append(el("p", null, `Automatic scale detection didn't run (${r.msg}). You can mark a ruler by hand.`)); return; }
      if (p.calibrated) {
        refPanel.classList.add("found");
        refPanel.append(el("h4", null, `✓ Scale confirmed: ${p.ppc.toFixed(1)} px/cm`));
        refPanel.append(el("p", null, p.scaleSource && p.scaleSource.startsWith("detected")
          ? `From the detected ${p.scaleSource === "detected-sticker" ? "sticker" : "ruler"}, which you confirmed. The wound area will be calculated in cm².`
          : "From the ruler line you marked. The wound area will be calculated in cm²."));
        const undo = el("button", "btn ghost small", "Remove scale"); undo.type = "button";
        undo.addEventListener("click", () => { p.cal = []; p.scaleSource = null; if (p.ref) p.ref.applied = false; updateCal(); renderRef(); draw(); refreshUI(); });
        const act = el("div", "ref-actions"); act.append(undo); refPanel.append(act);
        return;
      }
      if (r.state === "none" || r.dismissed) {
        refPanel.append(el("h4", null, r.dismissed ? "Suggestion ignored" : "No ruler or sticker found"));
        refPanel.append(el("p", null, "To get the wound size in cm², choose “Mark ruler” and drag a line along your ruler. " +
          "Without a confirmed scale the wound outline is still analysed, but no physical measurement is shown."));
        return;
      }
      const d = r.data;
      refPanel.classList.add("found");
      refPanel.append(el("h4", null, d.kind === "sticker" ? "Calibration sticker detected" : "Ruler detected"));
      refPanel.append(el("p", null, d.note));
      refPanel.append(el("p", null, `Suggested scale: ${d.px_per_cm.toFixed(1)} px/cm (the dashed line on the photo = ${d.cm} cm). ` +
        "It is not used until you confirm it."));
      const act = el("div", "ref-actions");
      const use = el("button", "btn primary small", "Use this scale"); use.type = "button";
      use.addEventListener("click", () => applyRef(false));
      const adj = el("button", "btn small", "Adjust the line"); adj.type = "button";
      adj.addEventListener("click", () => applyRef(true));
      const ign = el("button", "btn ghost small", "Ignore"); ign.type = "button";
      ign.addEventListener("click", () => { r.dismissed = true; renderRef(); draw(); });
      act.append(use, adj, ign); refPanel.append(act);
    }

    function drawSuggestion(p) {  // dashed preview of a detected (not yet confirmed) reference line
      const d = p.ref.data, s = k();
      const a = { x: d.p1[0] * p.scale, y: d.p1[1] * p.scale }, b = { x: d.p2[0] * p.scale, y: d.p2[1] * p.scale };
      ctx.save();
      ctx.lineWidth = 4 * s; ctx.strokeStyle = "rgba(0,0,0,.55)"; ctx.setLineDash([10 * s, 6 * s]);
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.lineWidth = 2.5 * s; ctx.strokeStyle = "#7FE3FF";
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.setLineDash([]);
      [a, b].forEach(q => { ctx.beginPath(); ctx.arc(q.x, q.y, 5 * s, 0, Math.PI * 2); ctx.fillStyle = "#7FE3FF"; ctx.fill(); });
      ctx.font = `${Math.round(14 * s)}px system-ui, sans-serif`; ctx.fillStyle = "#fff"; ctx.strokeStyle = "rgba(0,0,0,.7)"; ctx.lineWidth = 3 * s;
      const label = `suggested: ${d.cm} cm`, mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2 - 12 * s;
      ctx.strokeText(label, mx, my); ctx.fillText(label, mx, my);
      ctx.restore();
    }

    function el(tag, cls, text) {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function renderQuality() {
      if (!qPanel) return;
      const p = P();
      qPanel.innerHTML = "";
      if (!p || !p.q) { qPanel.hidden = true; return; }
      qPanel.hidden = false;
      const q = p.q, data = q.data || {};
      const overall = q.state === "done" ? data.overall : q.state === "error" ? "pending" : "loading";
      qPanel.className = `quality q-${overall}${p.qAck && q.state === "done" ? " collapsed" : ""}`;

      const head = el("div", "q-head");
      const ttl = el("div", "q-title");
      ttl.append(el("span", "q-shield", "✦"));
      const tt = el("div");
      tt.append(el("h3", null, "Smart Photo Quality Check"));
      tt.append(el("p", null, photos.length > 1 ? `Photo ${cur + 1} of ${photos.length}` : "Checked automatically before analysis"));
      ttl.append(tt); head.append(ttl);
      if (q.state === "loading") {
        const b = el("span", "q-badge q-loading"); b.append(el("span", "spinner")); b.append(document.createTextNode("Checking…")); head.append(b);
      } else if (q.state === "done") {
        head.append(el("span", `q-badge q-${data.overall}`, data.title));
      } else {
        head.append(el("span", "q-badge q-pending", "Not checked"));
      }
      qPanel.append(head);

      if (q.state === "error") {
        qPanel.append(el("p", "q-note", `We couldn't check this photo (${q.msg}). You can still continue.`));
        return;
      }

      if (p.qAck && q.state === "done") {  // compact summary after "Continue"
        const row = el("div", "q-compact");
        data.checks.forEach(c => { const d = el("span", `q-mini q-${c.status}`); d.title = `${c.label}: ${c.value}`; d.textContent = c.label; row.append(d); });
        const rv = el("button", "btn ghost small", "Review"); rv.type = "button";
        rv.addEventListener("click", () => { p.qAck = false; renderQuality(); });
        row.append(rv); qPanel.append(row);
        return;
      }

      const rows = el("ul", "q-rows");
      const items = q.state === "done" ? data.checks : [
        { label: "Image clarity" }, { label: "Lighting" }, { label: "Image resolution" }, { label: "Wound visibility" }];
      items.forEach(c => {
        const li = el("li", `q-row q-${c.status || "loading"}`);
        li.append(el("span", "q-ind", c.status ? Q_ICON[c.status] : ""));
        const txt = el("div", "q-txt"); txt.append(el("b", null, c.label));
        txt.append(el("small", null, c.status ? `${Q_WORD[c.status]}${c.status === "pending" ? "" : ""}` : "Checking…"));
        li.append(txt);
        li.append(el("span", "q-val", c.value || ""));
        rows.append(li);
      });
      qPanel.append(rows);
      if (q.state !== "done") return;

      const recs = el("ul", "q-recs");
      data.recommendations.forEach(t => recs.append(el("li", null, t)));
      qPanel.append(recs);
      (data.notes || []).forEach(t => qPanel.append(el("p", "q-info", t)));

      const act = el("div", "q-actions");
      const retake = el("button", "btn small", "↻ Retake / Choose another photo"); retake.type = "button";
      retake.addEventListener("click", () => { replaceAt = cur; replaceInput.click(); });
      act.append(retake);
      const go = el("button", "btn primary small", data.ready ? "Continue →" : "Fix issues to continue"); go.type = "button";
      go.disabled = !data.ready && !p.qOverride;
      go.addEventListener("click", () => {
        p.qAck = true; setMode("roi"); refreshUI();
        canvas.scrollIntoView({ behavior: "smooth", block: "center" });
      });
      act.append(go);
      if (!data.ready && !p.qOverride) {
        const anyway = el("button", "q-anyway", "Use this photo anyway"); anyway.type = "button";
        anyway.addEventListener("click", () => { p.qOverride = true; p.qAck = true; refreshUI(); });
        act.append(anyway);
      }
      qPanel.append(act);
    }

    function select(i) {
      cur = i;
      const p = P();
      if (!p) return;
      canvas.width = Math.round(p.img.naturalWidth * p.scale);
      canvas.height = Math.round(p.img.naturalHeight * p.scale);
      canvas.hidden = false;
      draw(); renderThumbs(); statusText(); syncChips(); renderQuality(); renderRef();
    }

    function remove(i) {
      URL.revokeObjectURL(photos[i].url);
      photos.splice(i, 1);
      if (!photos.length) { cur = -1; canvas.hidden = true; renderQuality(); }
      else select(Math.min(i, photos.length - 1));
      refreshUI();
    }

    function makeMain(i) {
      const [p] = photos.splice(i, 1);
      photos.unshift(p);
      select(0); refreshUI();
    }

    function renderThumbs() {
      if (!thumbs) return;
      thumbs.innerHTML = "";
      thumbs.hidden = photos.length < 2;
      photos.forEach((p, i) => {
        const b = document.createElement("div");
        b.className = "ph-thumb" + (i === cur ? " on" : "");
        b.tabIndex = 0; b.setAttribute("role", "button");
        b.title = (i === 0 ? "Main photo: " : `Photo ${i + 1}: `) + p.file.name;
        const im = document.createElement("img"); im.src = p.url; im.alt = ""; b.appendChild(im);
        if (p.q && p.q.state === "done") {
          const d = document.createElement("span"); d.className = `ph-q q-${p.q.data.overall}`;
          d.title = `Photo quality: ${p.q.data.title}`; b.appendChild(d);
        }
        if (i === 0) {
          const m = document.createElement("span"); m.className = "ph-main"; m.textContent = "Main"; b.appendChild(m);
        } else {
          const s = document.createElement("button"); s.type = "button"; s.className = "ph-star"; s.textContent = "★";
          s.title = "Make this the main photo"; s.setAttribute("aria-label", "Make main photo");
          s.addEventListener("click", e => { e.stopPropagation(); makeMain(i); }); b.appendChild(s);
        }
        const x = document.createElement("button"); x.type = "button"; x.className = "ph-x"; x.textContent = "✕";
        x.title = "Remove photo"; x.setAttribute("aria-label", "Remove photo");
        x.addEventListener("click", e => { e.stopPropagation(); remove(i); }); b.appendChild(x);
        b.addEventListener("click", () => select(i));
        b.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(i); } });
        thumbs.appendChild(b);
      });
    }

    function refreshUI() {
      const has = photos.length > 0;
      drop.classList.toggle("loaded", has);
      stage.classList.toggle("loaded", has);
      lazyEls.forEach(el => { el.hidden = !has; });  // only shown once a photo is in
      if (rulerBar) rulerBar.hidden = !(has && mode === "cal");
      if (changeBtn) changeBtn.hidden = !has;
      if (pickBtn) {
        pickBtn.hidden = photos.length >= MAX;
        (pickBtn.querySelector("span") || pickBtn).textContent = "Add photo";
      }
      if (countEl) {
        countEl.hidden = true;  // one photo per check-in: no "1 / 5 photos" counter
      }
      input.required = !has && input.hasAttribute("data-required");
      renderThumbs(); statusText();
      // Step 1 lasts until the quality check of the current photo has been reviewed.
      // On the simple three-step page the check is automatic, so a chosen photo is already at step 2.
      const simple = !!document.querySelector("#steps.three");
      const reviewing = !simple && qPanel && P() && P().q && !P().qAck;
      step(!has ? 1 : photos.some(p => p.calibrated) ? 3 : reviewing ? 1 : 2);
      renderQuality();
    }

    function statusText() {
      const p = P();
      if (roiStatus) roiStatus.textContent = p && p.roi && Math.abs(p.roi.w) > 6 && Math.abs(p.roi.h) > 6
        ? "✓ Wound marked" + (photos.length > 1 ? ` on photo ${cur + 1}` : "") : (p ? "Auto-detect" : initialRoiText);
      if (calStatus) calStatus.textContent = p && p.calibrated
        ? `✓ Calibrated (${p.ppc.toFixed(1)} px/cm)` + (photos.length > 1 ? ` on photo ${cur + 1}` : "") : initialCalText;
      if (calFlag) calFlag.value = photos[0] && photos[0].calibrated ? "1" : "0";
      if (roiStatus) roiStatus.classList.toggle("ok", roiStatus.textContent.startsWith("✓"));
      if (calStatus) calStatus.classList.toggle("ok", calStatus.textContent.startsWith("✓"));
    }

    input.addEventListener("change", () => { const fs = [...input.files]; input.value = ""; addFiles(fs); });
    replaceInput.addEventListener("change", () => {
      if (replaceInput.files[0] && replaceAt >= 0) replaceFile(replaceAt, replaceInput.files[0]);
      replaceInput.value = "";
    });
    if (changeBtn) changeBtn.addEventListener("click", () => { replaceAt = cur; replaceInput.click(); });

    ["dragenter", "dragover"].forEach(ev => stage.addEventListener(ev, e => { e.preventDefault(); stage.classList.add("drag"); }));
    ["dragleave", "drop"].forEach(ev => stage.addEventListener(ev, e => { e.preventDefault(); stage.classList.remove("drag"); }));
    stage.addEventListener("drop", e => addFiles([...e.dataTransfer.files]));

    function pos(e) {
      const r = canvas.getBoundingClientRect();
      return { x: (e.clientX - r.left) * (canvas.width / r.width), y: (e.clientY - r.top) * (canvas.height / r.height) };
    }

    function norm(r) {
      return { x: Math.min(r.x, r.x + r.w), y: Math.min(r.y, r.y + r.h), w: Math.abs(r.w), h: Math.abs(r.h) };
    }

    const k = () => canvas.width / (canvas.getBoundingClientRect().width || canvas.width); // canvas px per screen px
    let calDrag = -1, loupeAt = null;

    function draw() {
      const p = P();
      if (!p) return;
      ctx.drawImage(p.img, 0, 0, canvas.width, canvas.height);
      const lw = Math.max(2, canvas.width / 400);
      if (p.roi && p.roi.w && p.roi.h) {
        const r = norm(p.roi);
        ctx.save();
        ctx.fillStyle = "rgba(0,0,0,.35)";
        ctx.beginPath(); ctx.rect(0, 0, canvas.width, canvas.height); ctx.rect(r.x, r.y, r.w, r.h); ctx.fill("evenodd");
        ctx.strokeStyle = "#9BC4A9"; ctx.lineWidth = lw; ctx.setLineDash([lw * 4, lw * 2]);
        ctx.strokeRect(r.x, r.y, r.w, r.h);
        ctx.restore();
      }
      if (p.cal.length) drawRuler(p);
      else if (p.ref && p.ref.state === "found" && !p.ref.dismissed && !p.calibrated) drawSuggestion(p);
      if (loupeAt) drawLoupe(p, loupeAt);
    }

    // Ruler line: yellow line with end ticks, two big draggable dots and a length label.
    function drawRuler(p) {
      const s = k(), lw = 3 * s, r = 9 * s;
      const [a, b] = p.cal.length === 2 ? p.cal : [p.cal[0], p.cal[0]];
      ctx.save();
      ctx.lineCap = "round";
      if (p.cal.length === 2) {
        const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
        const nx = -(b.y - a.y) / len * 10 * s, ny = (b.x - a.x) / len * 10 * s;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
        ctx.moveTo(a.x - nx, a.y - ny); ctx.lineTo(a.x + nx, a.y + ny);
        ctx.moveTo(b.x - nx, b.y - ny); ctx.lineTo(b.x + nx, b.y + ny);
        ctx.strokeStyle = "rgba(42,30,26,.75)"; ctx.lineWidth = lw + 3 * s; ctx.stroke();
        ctx.strokeStyle = "#FBA17E"; ctx.lineWidth = lw; ctx.stroke();
        // label
        const label = `${+(p.cm).toFixed(2)} cm`;
        ctx.font = `600 ${13 * s}px Inter, system-ui, sans-serif`;
        const tw = ctx.measureText(label).width, mx = (a.x + b.x) / 2 + nx * 2.2, my = (a.y + b.y) / 2 + ny * 2.2;
        ctx.fillStyle = "rgba(42,30,26,.85)";
        ctx.beginPath(); ctx.roundRect(mx - tw / 2 - 7 * s, my - 11 * s, tw + 14 * s, 22 * s, 11 * s); ctx.fill();
        ctx.fillStyle = "#FBA17E"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(label, mx, my + 1 * s);
      }
      p.cal.forEach(q => {
        ctx.beginPath(); ctx.arc(q.x, q.y, r, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(251,161,126,.35)"; ctx.fill();
        ctx.lineWidth = 2.5 * s; ctx.strokeStyle = "#fff"; ctx.stroke();
        ctx.beginPath(); ctx.arc(q.x, q.y, 2 * s, 0, Math.PI * 2); ctx.fillStyle = "#FBA17E"; ctx.fill();
      });
      ctx.restore();
    }

    // Zoom bubble while dragging a ruler end, placed in the corner away from the finger.
    function drawLoupe(p, q) {
      const s = k(), R = 60 * s, zoom = 3;
      const cx = q.x < canvas.width / 2 ? canvas.width - R - 12 * s : R + 12 * s, cy = R + 12 * s;
      const srcR = R / zoom / p.scale;  // radius in original-image pixels
      ctx.save();
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.clip();
      ctx.drawImage(p.img, q.x / p.scale - srcR, q.y / p.scale - srcR, srcR * 2, srcR * 2, cx - R, cy - R, R * 2, R * 2);
      // show the line inside the bubble too
      if (p.cal.length === 2) {
        const t = v => ({ x: cx + (v.x - q.x) * zoom, y: cy + (v.y - q.y) * zoom });
        const a = t(p.cal[0]), b = t(p.cal[1]);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
        ctx.strokeStyle = "#FBA17E"; ctx.lineWidth = 2 * s; ctx.stroke();
      }
      ctx.beginPath(); ctx.moveTo(cx - 10 * s, cy); ctx.lineTo(cx + 10 * s, cy); ctx.moveTo(cx, cy - 10 * s); ctx.lineTo(cx, cy + 10 * s);
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5 * s; ctx.stroke();
      ctx.restore();
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 3 * s; ctx.stroke();
    }

    function updateCal() {
      const p = P();
      if (!p) return;
      if (p.cal.length !== 2) { p.calibrated = false; p.ppc = null; statusText(); return; }
      const dpx = Math.hypot(p.cal[1].x - p.cal[0].x, p.cal[1].y - p.cal[0].y) / p.scale; // original pixels
      if (dpx > 4 && p.cm > 0) {
        p.ppc = dpx / p.cm; p.calibrated = true;
        if (cur === 0 && ppcInput) ppcInput.value = p.ppc.toFixed(2);
        step(3);
      } else { p.calibrated = false; p.ppc = null; }
      statusText(); renderRef();
    }

    // Line length: quick chips or a custom number, remembered per photo.
    const chips = [...document.querySelectorAll(".ruler-chips .chip")];
    function syncChips() {
      const p = P(), cm = p ? p.cm : parseFloat(calCm && calCm.value) || 1;
      chips.forEach(c => { const on = +c.dataset.cm === cm; c.classList.toggle("active", on); c.setAttribute("aria-pressed", on); });
      if (calCm && parseFloat(calCm.value) !== cm) calCm.value = cm;
    }
    function setCm(cm) {
      if (!(cm > 0)) return;
      lastCm = cm;
      if (P()) { P().cm = cm; updateCal(); draw(); }
      syncChips();
    }
    chips.forEach(c => c.addEventListener("click", () => setCm(+c.dataset.cm)));
    if (calCm) calCm.addEventListener("input", () => setCm(parseFloat(calCm.value)));

    canvas.addEventListener("pointerdown", e => {
      const p = P();
      if (!p) return;
      e.preventDefault();
      const q = pos(e);
      try { canvas.setPointerCapture(e.pointerId); } catch (_) { /* synthetic events */ }
      if (mode === "roi") { p.roi = { x: q.x, y: q.y, w: 0, h: 0 }; dragging = true; draw(); return; }
      // Ruler: grab a dot if near one, else start a new line here.
      if (!(p.ref && p.ref.applied && p.cal.length === 2)) p.scaleSource = "manual-ruler";
      const hit = 22 * k();
      calDrag = p.cal.findIndex(c => Math.hypot(c.x - q.x, c.y - q.y) <= hit);
      if (calDrag < 0) {
        if (p.cal.length === 1) { p.cal.push(q); calDrag = 1; }       // tap-tap also works
        else { p.cal = [q, { x: q.x, y: q.y }]; calDrag = 1; }
      }
      loupeAt = p.cal[calDrag];
      updateCal(); draw();
    });
    canvas.addEventListener("pointermove", e => {
      const p = P();
      if (!p) return;
      const q = pos(e);
      if (dragging) { p.roi.w = q.x - p.roi.x; p.roi.h = q.y - p.roi.y; draw(); return; }
      if (calDrag >= 0) {
        q.x = Math.max(0, Math.min(canvas.width, q.x)); q.y = Math.max(0, Math.min(canvas.height, q.y));
        if (p.scaleSource && p.scaleSource.startsWith("detected")) p.scaleSource = "manual-ruler";  // adjusted by hand
        p.cal[calDrag] = q; loupeAt = q; updateCal(); draw(); return;
      }
      if (mode === "cal") {  // hover feedback: grab cursor over a dot
        const near = p.cal.some(c => Math.hypot(c.x - q.x, c.y - q.y) <= 22 * k());
        canvas.style.cursor = near ? "grab" : "crosshair";
      }
    });
    const endPointer = () => {
      const p = P();
      if (dragging) {
        dragging = false;
        if (!(p.roi && Math.abs(p.roi.w) > 6 && Math.abs(p.roi.h) > 6)) p.roi = null;
      }
      if (calDrag >= 0) {
        // A tap without dragging leaves one dot: the next tap finishes the line.
        if (p.cal.length === 2 && Math.hypot(p.cal[1].x - p.cal[0].x, p.cal[1].y - p.cal[0].y) < 8 * k()) p.cal = [p.cal[0]];
        calDrag = -1; loupeAt = null; updateCal();
      }
      if (p) { statusText(); draw(); }
    };
    canvas.addEventListener("pointerup", endPointer);
    canvas.addEventListener("pointercancel", endPointer);
    document.getElementById("clearBtn").addEventListener("click", () => {
      const p = P();
      if (!p) return;
      p.roi = null; p.cal = []; p.calibrated = false; p.ppc = null; p.scaleSource = null;
      if (p.ref) p.ref.applied = false;
      statusText(); draw(); renderRef();
    });

    function step(n) {  // progress indicator on the patient upload page (3 steps: photo, check, results)
      const steps = document.getElementById("steps");
      if (steps && steps.classList.contains("three")) n = { 1: 1, 2: 2, 3: 2, 4: 3 }[n] || n;
      document.querySelectorAll("#steps li").forEach(li => {
        const k = +li.dataset.step;
        li.classList.toggle("done", k < n);
        li.classList.toggle("on", k === n);
      });
    }

    function writeLegacyRoi() {  // single-photo fields mirror the main photo
      const f = n => form.querySelector(`[name=${n}]`);
      const p = photos[0];
      const r = p && p.roi ? norm(p.roi) : null;
      const set = (n, v) => { if (f(n)) f(n).value = v; };
      set("roi_x", r ? Math.round(r.x / p.scale) : ""); set("roi_y", r ? Math.round(r.y / p.scale) : "");
      set("roi_w", r ? Math.round(r.w / p.scale) : ""); set("roi_h", r ? Math.round(r.h / p.scale) : "");
    }

    form.addEventListener("submit", e => {
      if (qPanel && photos.length) {
        const busy = photos.findIndex(p => p.q && p.q.state === "loading");
        const bad = photos.findIndex(p => p.q && p.q.state === "done" && !p.q.data.ready && !p.qOverride);
        if (busy >= 0 || bad >= 0) {
          e.preventDefault();
          const i = bad >= 0 ? bad : busy;
          select(i); photos[i].qAck = false; renderQuality();
          flashMsg(bad >= 0 ? `Photo ${i + 1} needs a retake (see the quality check).` : "Still checking photo quality…");
          qPanel.scrollIntoView({ behavior: "smooth", block: "center" });
          return;
        }
      }
      if (photos.length) {
        const dt = new DataTransfer();
        photos.forEach(p => dt.items.add(p.file));
        input.files = dt.files;
        if (marksField) marksField.value = JSON.stringify(photos.map(p => {
          const r = p.roi ? norm(p.roi) : null;
          return {
            roi: r ? [r.x, r.y, r.w, r.h].map(v => Math.round(v / p.scale)) : null,
            ppc: p.calibrated ? +p.ppc.toFixed(3) : null,
            calibrated: !!p.calibrated,
            scale_source: p.calibrated ? (p.scaleSource || "manual-ruler") : null,
          };
        }));
        writeLegacyRoi();
      } else if (input.hasAttribute("data-required")) {
        e.preventDefault(); flashMsg("Add at least one photo."); if (countEl) countEl.hidden = false;
        return;
      }
      const btn = document.getElementById("submitBtn");
      btn.disabled = true; btn.textContent = photos.length > 1 ? `Analysing ${photos.length} photos…` : "Analysing…";
      step(4);
      const proc = document.getElementById("processing");
      if (proc && photos.length) {
        proc.hidden = false;
        proc.querySelectorAll(".proc-steps li").forEach((li, i) => setTimeout(() => li.classList.add("done"), 450 + i * 650));
      }
    });

    // The file input sits inside a hidden box once photos are in, so it can't be "required" natively.
    if (input.required) { input.setAttribute("data-required", ""); }
    refreshUI();
  }

  function csrf() {
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? m.content : "";
  }

  async function postJSON(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await r.json(); } catch (e) { /* non-JSON error page */ }
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  }

  /* Scan page: request the OpenRouter vision assessment, then reload to render it. */
  function aiPanel() {
    const panel = document.getElementById("aiPanel");
    if (!panel) return;
    const btn = document.getElementById("aiRun");
    async function run() {
      let status = document.getElementById("aiStatus");
      if (!status) {
        status = document.createElement("div");
        status.id = "aiStatus";
        panel.querySelector(".card-head").after(status);
      }
      status.className = "ai-loading";
      status.innerHTML = '<span class="spinner" aria-hidden="true"></span><span></span>';
      status.lastChild.textContent = "Analysing the photo with the AI model… this can take 10–30 seconds.";
      if (btn) { btn.disabled = true; btn.classList.add("loading"); }
      try {
        await postJSON(panel.dataset.url);
        window.location.reload();
      } catch (e) {
        status.className = "ai-error";
        status.setAttribute("role", "alert");
        status.textContent = e.message;
        if (btn) { btn.disabled = false; btn.classList.remove("loading"); }
      }
    }
    if (btn) btn.addEventListener("click", run);
    if (panel.dataset.auto === "1") run();
  }

  /* Wound page: conversational assistant grounded in this wound's data. */
  function assistant() {
    const box = document.getElementById("assistant");
    const form = document.getElementById("chatForm");
    if (!box || !form) return;
    const log = document.getElementById("chatLog");
    const input = document.getElementById("chatInput");
    const send = document.getElementById("chatSend");
    const clear = document.getElementById("chatClear");
    const key = `woundscan-chat-${box.dataset.url}`;
    let history = [];
    try { history = JSON.parse(sessionStorage.getItem(key) || "[]"); } catch (e) { history = []; }

    function bubble(role, text, cls) {
      const div = document.createElement("div");
      div.className = `msg ${role}${cls ? " " + cls : ""}`;
      div.textContent = text; // plain text: never inject model output as HTML
      log.appendChild(div);
      log.scrollTop = log.scrollHeight;
      return div;
    }
    function render() {
      log.innerHTML = "";
      history.forEach(t => bubble(t.role, t.content));
      log.hidden = history.length === 0;
      clear.hidden = history.length === 0;
    }
    async function ask(q) {
      q = q.trim();
      if (!q) return;
      log.hidden = false;
      bubble("user", q);
      const pending = bubble("assistant", "Thinking…", "pending");
      send.disabled = true; input.value = "";
      try {
        const data = await postJSON(box.dataset.url, { question: q, history });
        history.push({ role: "user", content: q }, { role: "assistant", content: data.answer });
        sessionStorage.setItem(key, JSON.stringify(history.slice(-20)));
        pending.classList.remove("pending");
        pending.textContent = data.answer;
        clear.hidden = false;
      } catch (e) {
        pending.className = "msg error";
        pending.textContent = e.message;
      } finally {
        send.disabled = false; input.focus();
        log.scrollTop = log.scrollHeight;
      }
    }
    form.addEventListener("submit", e => { e.preventDefault(); ask(input.value); });
    input.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); }
    });
    document.querySelectorAll("#chatChips .chip").forEach(c => c.addEventListener("click", () => ask(c.textContent)));
    clear.addEventListener("click", () => { history = []; sessionStorage.removeItem(key); render(); });
    render();
  }

  /* Toast notifications: auto-dismiss (paused on hover), close button. */
  function initToasts() {
    document.querySelectorAll("#toasts .toast").forEach((t, i) => {
      const close = () => { t.classList.add("out"); setTimeout(() => t.remove(), 260); };
      const x = t.querySelector(".toast-x");
      if (x) x.addEventListener("click", close);
      let timer = null;
      const arm = () => { timer = setTimeout(close, (t.classList.contains("error") ? 9000 : 5500) + i * 400); };
      t.addEventListener("mouseenter", () => clearTimeout(timer));
      t.addEventListener("mouseleave", arm);
      arm();
    });
  }

  /* Sidebar becomes a slide-in drawer on small screens. */
  function initSidebar() {
    const btn = document.getElementById("menuBtn");
    const scrim = document.getElementById("sideScrim");
    if (!btn) return;
    const set = open => {
      document.body.classList.toggle("side-open", open);
      btn.setAttribute("aria-expanded", open);
    };
    btn.addEventListener("click", () => set(!document.body.classList.contains("side-open")));
    if (scrim) scrim.addEventListener("click", () => set(false));
    document.addEventListener("keydown", e => { if (e.key === "Escape") set(false); });
    document.querySelectorAll("#side a").forEach(a => a.addEventListener("click", () => set(false)));
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { initToasts(); initSidebar(); });
  } else { initToasts(); initSidebar(); }

  /* WoundScan-styled confirmation box (replaces the browser's grey confirm popup). Resolves true only when the
     patient presses the action button; "Go back", Escape and clicking outside all keep things as they were. */
  const CF_ICONS = {
    trash: '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m3 0-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.5"/>',
  };
  const cfSvg = name => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${CF_ICONS[name]}</svg>`;
  window.WSConfirm = function ({ title, message = "", ok = "Delete", danger = true } = {}) {
    if (typeof HTMLDialogElement === "undefined") return Promise.resolve(window.confirm([title, message].filter(Boolean).join("\n\n")));
    return new Promise(resolve => {
      const back = document.activeElement;
      const d = document.createElement("dialog");
      d.className = "ph-del ws-confirm";
      d.setAttribute("aria-labelledby", "wsCfTitle");
      d.setAttribute("aria-describedby", "wsCfMsg");
      d.innerHTML = `<form method="dialog"><span class="ph-del-ic${danger ? "" : " neutral"}">${cfSvg(danger ? "trash" : "info")}</span>
        <h2 id="wsCfTitle"></h2><p id="wsCfMsg"></p>
        <div class="ph-del-foot"><button type="button" class="btn" data-no>Go back</button>
        <button type="button" class="btn ${danger ? "danger-solid" : "primary"}" data-yes>${danger ? cfSvg("trash") : ""}<span></span></button></div></form>`;
      d.querySelector("h2").textContent = title || "Are you sure?";
      const p = d.querySelector("p"); p.textContent = message; p.hidden = !message;
      d.querySelector("[data-yes] span").textContent = ok;
      d.querySelector("[data-no]").addEventListener("click", () => d.close("no"));
      d.querySelector("[data-yes]").addEventListener("click", () => d.close("yes"));
      d.addEventListener("click", e => { if (e.target === d) d.close("no"); });   // click on the dimmed backdrop
      d.addEventListener("close", () => {
        d.remove();
        if (back && document.contains(back) && back.focus) back.focus();
        resolve(d.returnValue === "yes");
      });
      document.body.appendChild(d);
      d.showModal();
      d.querySelector("[data-no]").focus();         // the safe choice has focus, so Enter never deletes by accident
    });
  };
  // "Delete X? Attached photos stay... This can't be undone." -> title = the question, message = the rest,
  // button = the action word ("Delete", "Archive", ...); only deleting and removing are shown in red.
  function confirmFromText(text) {
    const q = text.indexOf("?");
    const title = q > 0 && q < 160 ? text.slice(0, q + 1) : text;
    const message = q > 0 && q < 160 ? text.slice(q + 1).trim() : "";
    const verb = (title.match(/^\s*(Delete|Remove|Archive|Close|Cancel|Discard|Clear)\b/i) || [])[1] || "";
    const v = verb.toLowerCase();
    const ok = v === "cancel" ? "Yes, cancel it" : v === "close" ? "Yes, close it" : verb ? verb[0].toUpperCase() + v.slice(1) : "Continue";
    return window.WSConfirm({ title, message, ok, danger: v === "delete" || v === "remove" || v === "discard" || v === "clear" });
  }
  // Confirmation for destructive forms (data-confirm="..."): nothing is sent until the patient confirms.
  document.addEventListener("submit", e => {
    const form = e.target, msg = form.getAttribute && form.getAttribute("data-confirm");
    if (!msg || form.dataset.confirmed === "1") return;
    e.preventDefault();
    e.stopImmediatePropagation();
    const by = e.submitter;
    confirmFromText(msg).then(yes => {
      if (!yes) return;
      form.dataset.confirmed = "1";
      if (form.requestSubmit) form.requestSubmit(by && by.form === form ? by : undefined); else form.submit();
      setTimeout(() => { delete form.dataset.confirmed; }, 0);
    });
  }, true);

  // Collagen % auto-fills alginate % as the complement
  document.addEventListener("input", e => {
    const pair = e.target.dataset && e.target.dataset.pair;
    if (!pair) return;
    const other = e.target.form.querySelector(`[name=${pair}]`);
    const v = parseInt(e.target.value, 10);
    if (other && !isNaN(v) && v >= 0 && v <= 100) other.value = 100 - v;
  });

  /* Before/after slider: the range input sets how much of the top (week 1) image shows. */
  function compare() {
    document.querySelectorAll(".compare").forEach(c => {
      const input = c.querySelector("input[type=range]");
      const set = () => c.style.setProperty("--pos", `${input.value}%`);
      input.addEventListener("input", set); set();
    });
  }

  /* Scan result page: switch between isolated / tissue map / original / mask views. */
  function viewer() {
    const box = document.getElementById("viewer");
    if (!box) return;
    const img = document.getElementById("viewerImg");
    const cap = document.getElementById("viewerCap");
    const captions = [
      "The AI found the exact wound region (outlined) and separated it from the surrounding healthy skin (dimmed).",
      "Tissue map: red = healthy granulation, yellow = slough, black = necrotic, pink = new skin or other.",
      "Full photo with the wound isolated: everything outside the detected wound region is dimmed.",
      "Your original photo, as uploaded.",
      "Segmentation mask: white = wound region, black = healthy skin and background.",
    ];
    box.querySelectorAll(".seg-btn").forEach((b, i) => b.addEventListener("click", () => {
      box.querySelectorAll(".seg-btn").forEach(x => { x.classList.remove("active"); x.setAttribute("aria-selected", "false"); });
      b.classList.add("active"); b.setAttribute("aria-selected", "true");
      img.src = b.dataset.src; cap.textContent = captions[i];
    }));
  }

  /* Full-size photo viewer: any [data-lightbox] element opens its photo in a dialog. */
  function lightbox() {
    const dlg = document.getElementById("lightbox");
    if (!dlg || typeof dlg.showModal !== "function") return;
    const img = document.getElementById("lightboxImg");
    const cap = document.getElementById("lightboxCap");
    document.addEventListener("click", e => {
      const t = e.target.closest("[data-lightbox]");
      if (!t) return;
      dlg.classList.add("loading");
      img.alt = t.dataset.caption || "Wound photo";
      cap.textContent = t.dataset.caption || "";
      img.src = t.dataset.lightbox;
      dlg.showModal();
    });
    img.addEventListener("load", () => dlg.classList.remove("loading"));
    img.addEventListener("error", () => { dlg.classList.remove("loading"); cap.textContent = "This photo couldn't be loaded."; });
    dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener("close", () => { img.removeAttribute("src"); });
  }

  /* My Wounds: search / status filter / sort over the server-rendered cards (the server already limited
     them to the signed-in patient's own wounds), plus the Add Wound dialog. */
  function woundsPage() {
    const list = document.getElementById("mwList");
    const q = document.getElementById("mwSearch"), st = document.getElementById("mwStatus"), so = document.getElementById("mwSort");
    const none = document.getElementById("mwNone"), count = document.getElementById("mwCount");
    if (list && q && st && so) {
      const cards = [...list.children];
      const apply = () => {
        const term = q.value.trim().toLowerCase().replace(/^#/, "");
        let shown = 0;
        cards.forEach(c => {
          const ok = (!term || c.dataset.search.includes(term)) && (st.value === "all" || c.dataset.status === st.value);
          c.hidden = !ok; if (ok) shown++;
        });
        const key = so.value === "updated" ? "updated" : "created", dir = so.value === "created-asc" ? 1 : -1;
        cards.slice().sort((a, b) => (a.dataset[key] < b.dataset[key] ? -1 : a.dataset[key] > b.dataset[key] ? 1 : 0) * dir)
          .forEach(c => list.appendChild(c));
        if (none) none.hidden = shown > 0;
        if (count) count.textContent = `${shown} of ${cards.length}`;
      };
      [q, st, so].forEach(el => el.addEventListener(el === q ? "input" : "change", apply));
      apply();
    }
    const dlg = document.getElementById("addWound");
    if (dlg) {
      document.querySelectorAll("[data-open-add]").forEach(b => b.addEventListener("click", () => {
        dlg.showModal(); const f = dlg.querySelector("input[name=location]"); if (f) f.focus();
      }));
      dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
    }
  }

  // Sign-in backdrop: very gentle pointer parallax (CSS eases it). Off for reduced motion and touch screens.
  (function backdropParallax() {
    const bg = document.querySelector(".bio-bg");
    if (!bg || matchMedia("(prefers-reduced-motion: reduce)").matches || !matchMedia("(hover: hover) and (pointer: fine)").matches) return;
    let x = 0, y = 0, queued = false;
    addEventListener("pointermove", e => {
      x = e.clientX / innerWidth * 2 - 1; y = e.clientY / innerHeight * 2 - 1;
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; bg.style.setProperty("--px", x.toFixed(3)); bg.style.setProperty("--py", y.toFixed(3)); });
    }, { passive: true });
  })();

  /* ⋮ menus (photos: View / Download / Delete; wound cards: View / Upload / Delete) and their delete dialogs.
     Nothing is deleted until the user presses "Delete Photo" in the dialog; the server checks ownership. */
  function photoMenus() {
    const menus = [...document.querySelectorAll("[data-ph-menu]")];
    const closeAll = except => menus.forEach(m => {
      if (m === except) return;
      m.querySelector(".ph-menu-list").hidden = true;
      m.querySelector(".ph-menu-btn").setAttribute("aria-expanded", "false");
      m.classList.remove("open");
    });
    menus.forEach(m => {
      const btn = m.querySelector(".ph-menu-btn"), list = m.querySelector(".ph-menu-list");
      const items = () => [...list.querySelectorAll("[role=menuitem]")];
      btn.addEventListener("click", e => {
        e.stopPropagation();
        const open = list.hidden;
        closeAll(m);
        list.hidden = !open;
        m.classList.toggle("open", open);
        btn.setAttribute("aria-expanded", String(open));
        if (open) {  // keep the menu inside the viewport
          list.classList.toggle("up", btn.getBoundingClientRect().bottom + list.offsetHeight + 12 > window.innerHeight);
          items()[0].focus();
        }
      });
      list.addEventListener("keydown", e => {
        const it = items(), i = it.indexOf(document.activeElement);
        if (e.key === "ArrowDown") { e.preventDefault(); it[(i + 1) % it.length].focus(); }
        if (e.key === "ArrowUp") { e.preventDefault(); it[(i - 1 + it.length) % it.length].focus(); }
        if (e.key === "Escape") { closeAll(); btn.focus(); }
      });
      list.addEventListener("click", e => { if (e.target.closest("[role=menuitem]")) closeAll(); });
    });
    document.addEventListener("click", e => { if (!e.target.closest("[data-ph-menu]")) closeAll(); });
    document.addEventListener("keydown", e => { if (e.key === "Escape") closeAll(); });

    // Confirmation dialogs: nothing is posted until the user presses the dialog's delete button.
    const bindDelete = (dialogId, attr) => {
      const dlg = document.getElementById(dialogId);
      if (!dlg || typeof dlg.showModal !== "function") return;
      const form = dlg.querySelector("form"), go = dlg.querySelector("[data-go]");
      const which = dlg.querySelector("[data-which]"), note = dlg.querySelector("[data-note]");
      const goHtml = go.innerHTML;
      document.addEventListener("click", e => {
        const t = e.target.closest(`[${attr}]`);
        if (!t) return;
        form.action = t.getAttribute(attr);
        which.textContent = t.dataset.caption || "";
        note.textContent = t.dataset.note || "";
        note.hidden = !t.dataset.note;
        go.disabled = false;
        go.innerHTML = goHtml;
        dlg.showModal();
      });
      dlg.querySelector("[data-cancel]").addEventListener("click", () => dlg.close());
      dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
      form.addEventListener("submit", e => {
        if (!form.getAttribute("action")) { e.preventDefault(); return; }
        go.disabled = true;  // one request only
        go.textContent = "Deleting…";
      });
    };
    bindDelete("photoDelete", "data-delete-photo");
    bindDelete("woundDelete", "data-delete-wound");
  }


  /* ------------------------------------------------------------------ Healing Progress graph
     One series: recorded wound area (cm²) at each valid, ruler-calibrated measurement, on the date the photo
     was taken. Dates arrive as local "YYYY-MM-DDTHH:MM" strings and are read as UTC on purpose, so the same
     calendar day is shown whatever the viewer's timezone. Nothing is interpolated except the visual curve
     between two real points (monotone, so it never overshoots either value). */
  function progressChart(root) {
    if (!root) return;
    const src = root.querySelector("#hpChartData");
    const plot = root.querySelector(".hp-plot");
    if (!src || !plot) return;
    const data = JSON.parse(src.textContent);
    const all = (data.points || []).map(p => Object.assign({}, p, { ts: Date.parse(p.t + ":00Z") }))
      .sort((a, b) => a.ts - b.ts || a.id - b.id);
    const markers = (data.markers || []).map(m => Object.assign({}, m, { ts: Date.parse(m.t + ":00Z") }));
    // Closure events are drawn as separate markers, never as a 0 cm² point on the line.
    const closures = (data.closures || []).map(m => Object.assign({}, m, { ts: Date.parse(m.t + ":00Z") }));
    // Check-ins without a valid measurement: hollow markers on the date axis, never a value on the line.
    const gaps = (data.gaps || []).map(m => Object.assign({}, m, { ts: Date.parse(m.t + ":00Z") }));
    const today = Date.parse(data.today + "T23:59:59Z");
    const msg = root.querySelector(".hp-range-msg");
    const DAY = 864e5;
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const fmt = (ts, o) => new Date(ts).toLocaleDateString("en-GB", Object.assign({ timeZone: "UTC" }, o));
    const dShort = ts => fmt(ts, { day: "2-digit", month: "short" });
    const dLong = ts => fmt(ts, { day: "2-digit", month: "short", year: "numeric" });
    const tm = ts => new Date(ts).toISOString().slice(11, 16);
    const signed = (v, d) => (v > 0 ? "+" : v < 0 ? "−" : "±") + Math.abs(v).toFixed(d);
    const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
    let range = "all", animated = false, pinned = null, keepId = null;  // keepId: selected point survives redraws

    /* Fritsch–Carlson monotone cubic: smooth, but never above/below the two real values it joins. */
    function smooth(P) {
      if (P.length < 3) return P.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
      const n = P.length, dx = [], m = [], t = [];
      for (let i = 0; i < n - 1; i++) { dx[i] = P[i + 1][0] - P[i][0]; m[i] = dx[i] ? (P[i + 1][1] - P[i][1]) / dx[i] : 0; }
      t[0] = m[0]; t[n - 1] = m[n - 2];
      for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
      for (let i = 0; i < n - 1; i++) {
        if (!m[i]) { t[i] = t[i + 1] = 0; continue; }
        const a = t[i] / m[i], b = t[i + 1] / m[i], h = a * a + b * b;
        if (h > 9) { const k = 3 / Math.sqrt(h); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
      }
      let d = `M${P[0][0].toFixed(1)},${P[0][1].toFixed(1)}`;
      for (let i = 0; i < n - 1; i++) {
        const h = dx[i] / 3;
        d += `C${(P[i][0] + h).toFixed(1)},${(P[i][1] + h * t[i]).toFixed(1)} ${(P[i + 1][0] - h).toFixed(1)},${(P[i + 1][1] - h * t[i + 1]).toFixed(1)} ${P[i + 1][0].toFixed(1)},${P[i + 1][1].toFixed(1)}`;
      }
      return d;
    }

    function tickDays(spanDays, maxTicks) {
      const steps = [1, 2, 3, 7, 14, 30, 61, 91, 182, 365];
      return steps.find(s => spanDays / s <= maxTicks) || 365;
    }

    function render() {
      const pts = range === "all" ? all : all.filter(p => p.ts >= today - (+range) * DAY);
      plot.innerHTML = "";
      pinned = null;
      document.removeEventListener("keydown", onKey); document.removeEventListener("click", onDocClick);
      if (!pts.length) {
        msg.hidden = false;
        const lastTs = all[all.length - 1].ts;
        msg.innerHTML = `No valid measurements in this period. Your latest valid measurement is from <b>${dLong(lastTs)}</b>. ` +
          `<button type="button" class="linklike" data-all>Show all time</button>`;
        msg.querySelector("[data-all]").onclick = () => setRange("all");
        return;
      }
      msg.hidden = pts.length > 1 || all.length < 2;
      if (pts.length === 1 && all.length > 1) msg.textContent = "Only one valid measurement in this period, so no trend line is drawn.";

      const W = Math.max(300, plot.clientWidth || 720), compact = W < 560;
      const H = compact ? 260 : 340;
      const M = { l: compact ? 40 : 52, r: compact ? 18 : 30, t: 30, b: 44 };
      const iw = W - M.l - M.r, ih = H - M.t - M.b;
      const cls = closures.filter(k => k.ts >= pts[0].ts && (range === "all" || k.ts >= today - (+range) * DAY));
      const gps = gaps.filter(k => range === "all" || k.ts >= today - (+range) * DAY);
      let x0 = Math.min(pts[0].ts, ...gps.map(k => k.ts)), x1 = Math.max(pts[pts.length - 1].ts, ...cls.map(k => k.ts), ...gps.map(k => k.ts));
      if (x1 - x0 < 2 * DAY) { x0 -= 3 * DAY; x1 += 3 * DAY; }
      const pad = (x1 - x0) * 0.05; x0 -= pad; x1 += pad;
      const yMaxRaw = Math.max(...pts.map(p => p.area), all[0].area) * 1.18 || 1;
      const yStep = niceStep(yMaxRaw, compact ? 4 : 5), yTop = Math.ceil(yMaxRaw / yStep) * yStep;
      const sx = ts => M.l + ((ts - x0) / (x1 - x0)) * iw;
      const sy = v => M.t + ih - (v / yTop) * ih;

      const last = pts[pts.length - 1];
      const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "hp-svg", role: "img",
        "aria-label": `Recorded wound area: ${pts.length} valid measurement${pts.length > 1 ? "s" : ""} from ${dLong(pts[0].ts)} to ${dLong(last.ts)}; ` +
          `first ${pts[0].area.toFixed(2)} square centimetres, latest ${last.area.toFixed(2)} square centimetres. Full values are in the measurement history table.` }, plot);
      const defs = svgEl("defs", {}, svg);
      const gid = "hpFill" + Math.random().toString(36).slice(2, 7);
      const grad = svgEl("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
      svgEl("stop", { offset: "0%", "stop-color": "#FBA17E", "stop-opacity": .30 }, grad);
      svgEl("stop", { offset: "70%", "stop-color": "#FFD0BA", "stop-opacity": .10 }, grad);
      svgEl("stop", { offset: "100%", "stop-color": "#FFD0BA", "stop-opacity": 0 }, grad);
      const lg = svgEl("linearGradient", { id: gid + "l", x1: 0, y1: 0, x2: 1, y2: 0 }, defs);
      svgEl("stop", { offset: "0%", "stop-color": "#C96B45" }, lg);
      svgEl("stop", { offset: "100%", "stop-color": "#E58A52" }, lg);

      // grid + axes
      const g = svgEl("g", { class: "hp-grid" }, svg);
      for (let v = 0; v <= yTop + 1e-9; v += yStep) {
        svgEl("line", { x1: M.l, x2: M.l + iw, y1: sy(v), y2: sy(v), class: v === 0 ? "base" : "" }, g);
        svgEl("text", { x: M.l - 10, y: sy(v) + 4, "text-anchor": "end", class: "hp-ylab" }, g).textContent = v.toFixed(yStep < 1 ? 1 : 0);
      }
      svgEl("text", { x: M.l - 10, y: M.t - 14, "text-anchor": "end", class: "hp-unit" }, g).textContent = "cm²";
      const spanDays = (x1 - x0) / DAY, step = tickDays(spanDays, Math.max(3, Math.floor(iw / 92)));
      const startDay = Math.ceil(x0 / DAY / step) * step;
      for (let dd = startDay; dd * DAY <= x1; dd += step) {
        const ts = dd * DAY, x = sx(ts);
        if (x < M.l + 8 || x > M.l + iw - 8) continue;
        svgEl("line", { x1: x, x2: x, y1: M.t + ih, y2: M.t + ih + 5, class: "tick" }, g);
        svgEl("text", { x, y: M.t + ih + 20, "text-anchor": "middle", class: "hp-xlab" }, g).textContent =
          spanDays > 400 ? fmt(ts, { month: "short", year: "2-digit" }) : dShort(ts);
      }

      // treatment entries (sage, recessive)
      markers.filter(k => k.ts >= x0 && k.ts <= x1).forEach(k => {
        const x = sx(k.ts), mg = svgEl("g", { class: "hp-tx" }, svg);
        svgEl("line", { x1: x, x2: x, y1: M.t, y2: M.t + ih }, mg);
        svgEl("path", { d: `M${x},${M.t + ih - 7}l5,5l-5,5l-5,-5z`, transform: "translate(0,-1)" }, mg);
        svgEl("title", {}, mg).textContent = `Treatment entry · ${k.event}${k.product ? " · " + k.product : ""} · ${dLong(k.ts)}`;
      });

      // closure events: AI-suggested (dashed) vs clinician-confirmed (solid); labelled, no data point
      cls.forEach(k => {
        const x = sx(k.ts), cg = svgEl("g", { class: "hp-closure" + (k.confirmed ? " confirmed" : "") }, svg);
        svgEl("line", { x1: x, x2: x, y1: M.t - 6, y2: M.t + ih }, cg);
        svgEl("circle", { cx: x, cy: M.t - 6, r: 4 }, cg);
        const lab = svgEl("text", { x: x - 6, y: M.t - 12, "text-anchor": "end", class: "hp-closure-lab" }, cg);
        lab.textContent = k.confirmed ? "Closure confirmed" : "Possible closure (AI)";
        svgEl("title", {}, cg).textContent = (k.confirmed ? "Wound closure confirmed by a clinician" :
          "Possible wound closure detected by photo analysis - requires clinical confirmation") + ` · photo of ${dLong(k.ts)}`;
      });

      // missing measurements: a hollow marker on the axis at the photo's date, linked to the check-in
      gps.forEach(k => {
        const x = sx(k.ts), a = svgEl("a", { href: k.href, class: "hp-gap" }, svg);
        svgEl("path", { d: `M${x},${M.t + ih - 6}l6,6l-6,6l-6,-6z` }, a);
        svgEl("title", {}, a).textContent = `No measurement plotted · ${dLong(k.ts)} · ${k.reason}`;
      });

      // initial reference
      const ref = all[0], ry = sy(ref.area);
      svgEl("line", { x1: M.l, x2: M.l + iw, y1: ry, y2: ry, class: "hp-ref" }, svg);
      const refLabel = svgEl("text", { x: M.l + iw, y: ry - 7, "text-anchor": "end", class: "hp-ref-lab" }, svg);
      refLabel.textContent = `Initial ${ref.area.toFixed(2)} cm²`;

      // series
      const P = pts.map(p => [sx(p.ts), sy(p.area)]);
      const line = smooth(P);
      if (pts.length > 1) {
        const area = svgEl("path", { d: `${line}L${P[P.length - 1][0].toFixed(1)},${sy(0)}L${P[0][0].toFixed(1)},${sy(0)}Z`, fill: `url(#${gid})`, class: "hp-area" }, svg);
        const path = svgEl("path", { d: line, stroke: `url(#${gid}l)`, class: "hp-line" }, svg);
        if (!animated && !reduce) {
          const len = path.getTotalLength();
          path.style.strokeDasharray = len; path.style.strokeDashoffset = len;
          area.style.opacity = 0;
          requestAnimationFrame(() => {
            path.style.transition = "stroke-dashoffset .9s cubic-bezier(.2,.7,.2,1)";
            area.style.transition = "opacity .9s ease .25s";
            path.style.strokeDashoffset = 0; area.style.opacity = 1;
          });
        }
      }
      animated = true;

      // crosshair + points
      const cross = svgEl("line", { class: "hp-cross", y1: M.t, y2: M.t + ih, visibility: "hidden" }, svg);
      const halo = svgEl("circle", { class: "hp-halo", cx: P[P.length - 1][0], cy: P[P.length - 1][1], r: 12 }, svg);
      const dots = pts.map((p, i) => {
        const isLast = i === pts.length - 1;
        const c = svgEl("circle", { class: "hp-pt" + (isLast ? " last" : ""), cx: P[i][0], cy: P[i][1], r: isLast ? 6 : 5,
          tabindex: 0, role: "button",
          "aria-label": `${dLong(p.ts)}: ${p.area.toFixed(2)} square centimetres. Press Enter to keep the details open.` }, svg);
        c.addEventListener("focus", () => show(i));
        c.addEventListener("blur", () => { if (pinned === null) hide(); });
        c.addEventListener("keydown", e => {
          if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); dots[Math.max(0, Math.min(dots.length - 1, i + (e.key === "ArrowRight" ? 1 : -1)))].focus(); }
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pin(i); }
          if (e.key === "Escape") { unpin(); c.blur(); }
        });
        return c;
      });
      void halo;

      // direct label on the latest value (pill)
      const lx = P[P.length - 1][0], ly = P[P.length - 1][1];
      const lbl = svgEl("g", { class: "hp-last" }, svg);
      const txt = `${last.area.toFixed(2)} cm²`, bw = txt.length * 7 + 16;
      const bx = Math.min(Math.max(lx - bw / 2, M.l), M.l + iw - bw), by = Math.max(ly - 36, 4);
      svgEl("rect", { x: bx, y: by, width: bw, height: 22, rx: 11 }, lbl);
      svgEl("text", { x: bx + bw / 2, y: by + 15, "text-anchor": "middle" }, lbl).textContent = txt;

      // hover layer
      const hit = svgEl("rect", { x: M.l - 10, y: M.t - 10, width: iw + 20, height: ih + 20, fill: "transparent", class: "hp-hit" }, svg);
      svg.insertBefore(hit, dots[0]);
      const tip = document.createElement("div");
      tip.className = "hp-tip"; tip.hidden = true; tip.setAttribute("role", "status");
      plot.appendChild(tip);

      function nearest(evt) {
        const r = svg.getBoundingClientRect(), vx = ((evt.clientX - r.left) / r.width) * W;
        let best = 0;
        P.forEach((q, i) => { if (Math.abs(q[0] - vx) < Math.abs(P[best][0] - vx)) best = i; });
        return best;
      }
      function show(i) {
        const p = pts[i];
        cross.setAttribute("x1", P[i][0]); cross.setAttribute("x2", P[i][0]); cross.setAttribute("visibility", "visible");
        dots.forEach((c, j) => c.classList.toggle("on", j === i));
        const rows = [];
        if (p.length && p.width) rows.push(["Length × width", `${p.length.toFixed(1)} × ${p.width.toFixed(1)} cm`]);
        if (p.prev !== null && p.prev !== undefined) rows.push(["vs previous", `${signed(p.prev, 2)} cm² (${signed(p.prev_pct, 1)}%)`]);
        if (p.first !== null && p.first !== undefined) rows.push(["vs initial", `${signed(p.first, 2)} cm² (${signed(p.first_pct, 1)}%)`]);
        if (p.conf !== null && p.conf !== undefined) rows.push(["Outline confidence", `${Math.round(p.conf * 100)}%`]);
        tip.innerHTML =
          `<div class="hp-tip-head"><img src="${esc(p.thumb)}" alt="" onerror="this.remove()"><div>` +
          `<span class="hp-tip-date">${dLong(p.ts)} · ${tm(p.ts)}</span>` +
          `<b class="hp-tip-val">${p.area.toFixed(2)}<small> cm²</small></b>` +
          `<span class="hp-tip-status">● Measured · ruler-calibrated${p.ai ? " · AI reviewed" : ""}</span></div></div>` +
          (rows.length ? `<dl>${rows.map(r => `<div><dt>${r[0]}</dt><dd>${r[1]}</dd></div>`).join("")}</dl>` : "") +
          (p.notes ? `<p class="hp-tip-note">“${esc(p.notes)}”</p>` : "") +
          `<a class="hp-tip-link" href="${esc(p.href)}">Open photo details →</a>`;
        tip.hidden = false;
        const r = svg.getBoundingClientRect(), k = r.width / W;
        const px = P[i][0] * k, py = P[i][1] * k;
        const tw = tip.offsetWidth, th = tip.offsetHeight, cw = plot.clientWidth;
        let left = px + 16; if (left + tw > cw - 4) left = px - tw - 16; if (left < 4) left = Math.max(4, Math.min(cw - tw - 4, px - tw / 2));
        let top = py - th / 2; top = Math.max(4, Math.min(top, r.height - th + 40));
        if (left === Math.max(4, Math.min(cw - tw - 4, px - tw / 2))) top = py + 18;
        tip.style.left = left + "px"; tip.style.top = top + "px";
        tip.classList.toggle("pinned", pinned === i);
      }
      function hide() { if (pinned !== null) return; cross.setAttribute("visibility", "hidden"); tip.hidden = true; dots.forEach(c => c.classList.remove("on")); }
      function pin(i) { pinned = i; keepId = pts[i].id; show(i); }
      function unpin() { pinned = null; keepId = null; hide(); }
      hit.addEventListener("pointermove", e => { if (pinned === null && e.pointerType === "mouse") show(nearest(e)); });
      hit.addEventListener("pointerleave", e => { if (e.pointerType === "mouse") hide(); });
      hit.addEventListener("click", e => { const i = nearest(e); if (pinned === i) unpin(); else pin(i); });
      dots.forEach((c, i) => {
        c.addEventListener("pointerenter", e => { if (pinned === null && e.pointerType === "mouse") show(i); });
        c.addEventListener("click", () => { if (pinned === i) unpin(); else pin(i); });
      });
      onKey = e => { if (e.key === "Escape") unpin(); };
      onDocClick = e => { if (pinned !== null && !plot.contains(e.target)) unpin(); };
      document.addEventListener("keydown", onKey); document.addEventListener("click", onDocClick);
      const keep = pts.findIndex(p => p.id === keepId);
      if (keep >= 0) pin(keep); else keepId = null;
    }
    let onKey = () => {}, onDocClick = () => {};

    function setRange(r) {
      range = r;
      root.querySelectorAll("[data-range]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.range === r)));
      render();
    }
    root.querySelectorAll("[data-range]").forEach(b => b.addEventListener("click", () => setRange(b.dataset.range)));
    render();
    let rw = plot.clientWidth;
    if (window.ResizeObserver) new ResizeObserver(() => { if (Math.abs(plot.clientWidth - rw) > 8) { rw = plot.clientWidth; render(); } }).observe(plot);
  }

  /* Healing Progress page: "show all" activity, AI-written insights on request. */
  function progressPage() {
    const more = document.querySelector("[data-tl-more]");
    if (more) more.addEventListener("click", () => {
      document.querySelectorAll(".hp-tl .hp-more").forEach(li => li.classList.remove("hp-more"));
      more.remove();
    });
    const form = document.querySelector("[data-ins-ai]");
    if (!form) return;
    const body = document.querySelector("[data-ins-body]"), status = form.querySelector("[data-ins-status]");
    const btn = form.querySelector("button");
    form.addEventListener("submit", async e => {
      e.preventDefault();
      btn.disabled = true; status.textContent = "Writing… this can take up to a minute.";
      try {
        const r = await fetch(form.action, { method: "POST", body: new FormData(form), headers: { "X-CSRF-Token": csrf() } });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.error || `Request failed (${r.status})`);
        body.innerHTML = "";
        const src = document.createElement("p"); src.className = "hp-ins-src";
        src.innerHTML = '<span class="pill ai-pill">AI-generated</span>';
        src.appendChild(document.createTextNode(` ${d.model || ""} · from de-identified records · not verified`));
        body.appendChild(src);
        (d.paragraphs || []).forEach(t => { const p = document.createElement("p"); p.textContent = t; body.appendChild(p); });
        status.textContent = "Refresh the page to return to the recorded-data summary.";
      } catch (err) {
        status.textContent = err.message;
      } finally { btn.disabled = false; }
    });
  }

  /* Compact at-a-glance line (My Wounds detail). The full interactive graph lives on Healing Progress. */
  function sparkline(container, summary) {
    const pts = (summary.series || []).map(p => ({ ts: Date.parse(p.date + "T00:00:00Z"), area: p.area }));
    if (!container || pts.length < 2) return;
    const W = 640, H = 120, m = { l: 8, r: 70, t: 14, b: 22 };
    const x0 = pts[0].ts, x1 = Math.max(pts[pts.length - 1].ts, x0 + 864e5);
    const yTop = Math.max(...pts.map(p => p.area)) * 1.15;
    const sx = t => m.l + (t - x0) / (x1 - x0) * (W - m.l - m.r), sy = v => m.t + (1 - v / yTop) * (H - m.t - m.b);
    const fd = t => new Date(t).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });
    container.innerHTML = "";
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark-svg", role: "img",
      "aria-label": `Recorded area from ${pts[0].area.toFixed(2)} to ${pts[pts.length - 1].area.toFixed(2)} square centimetres` }, container);
    const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p.ts).toFixed(1)},${sy(p.area).toFixed(1)}`).join("");
    svgEl("path", { d: `${d}L${sx(pts[pts.length - 1].ts)},${sy(0)}L${sx(pts[0].ts)},${sy(0)}Z`, class: "spark-fill" }, svg);
    svgEl("path", { d, class: "spark-line" }, svg);
    pts.forEach((p, i) => svgEl("circle", { cx: sx(p.ts), cy: sy(p.area), r: i === pts.length - 1 ? 4.5 : 3, class: "spark-pt" + (i === pts.length - 1 ? " last" : "") }, svg));
    const L = pts[pts.length - 1];
    svgEl("text", { x: sx(L.ts) + 10, y: sy(L.area) + 4, class: "spark-lab" }, svg).textContent = `${L.area.toFixed(2)} cm²`;
    svgEl("text", { x: m.l, y: H - 4, class: "spark-ax" }, svg).textContent = fd(pts[0].ts);
    svgEl("text", { x: W - m.r, y: H - 4, class: "spark-ax", "text-anchor": "end" }, svg).textContent = fd(L.ts);
  }

  // Manual correction on a stored photo: drag a box (everyone) or trace the outline (clinicians).
  // Coordinates are converted to the photo's own pixels; the server re-analyses and validates.
  function correctTool() {
    const root = document.querySelector("[data-correct]");
    if (!root) return;
    const form = root.querySelector("[data-correct-form]");
    const stage = root.querySelector("[data-correct-stage]");
    const img = stage.querySelector("img");
    const cv = stage.querySelector("canvas");
    const ctx = cv.getContext("2d");
    const submit = root.querySelector("[data-correct-submit]");
    const hint = root.querySelector("[data-correct-hint]");
    const modeInput = root.querySelector("[data-correct-mode]");
    const f = (n) => form.elements[n];
    let tool = "box", box = null, pts = [], drawing = false, start = null;
    const hints = {
      box: "Drag a snug box around the scab or open area itself, with only a thin margin of skin. The box only shows where to look: the AI then has to find the wound edge inside it, and nothing changes if it can't find it reliably. The original photo is kept unchanged.",
      trace: "Hold and draw slowly along the outer edge of the wound (scab or open area) all the way round; release to close the outline. Zoom in first if you can. This is saved as your own outline, not as an AI detection.",
    };

    function size() {
      const r = img.getBoundingClientRect();
      cv.width = Math.round(r.width * devicePixelRatio);
      cv.height = Math.round(r.height * devicePixelRatio);
      cv.style.width = r.width + "px";
      cv.style.height = r.height + "px";
      draw();
    }
    function toImg(e) { // pointer -> natural image pixels
      const r = cv.getBoundingClientRect();
      const x = Math.min(Math.max(e.clientX - r.left, 0), r.width);
      const y = Math.min(Math.max(e.clientY - r.top, 0), r.height);
      return [x * img.naturalWidth / r.width, y * img.naturalHeight / r.height];
    }
    function toCanvas(p) { return [p[0] * cv.width / img.naturalWidth, p[1] * cv.height / img.naturalHeight]; }
    function draw() {
      ctx.clearRect(0, 0, cv.width, cv.height);
      ctx.lineWidth = 2 * devicePixelRatio;
      ctx.strokeStyle = "#C96B45";
      ctx.fillStyle = "rgba(229,138,82,.18)";
      if (tool === "box" && box) {
        const a = toCanvas([box[0], box[1]]), b = toCanvas([box[0] + box[2], box[1] + box[3]]);
        ctx.fillRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
        ctx.setLineDash([6 * devicePixelRatio, 4 * devicePixelRatio]);
        ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
        ctx.setLineDash([]);
      } else if (tool === "trace" && pts.length > 1) {
        ctx.beginPath();
        pts.map(toCanvas).forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
        if (!drawing) { ctx.closePath(); ctx.fill(); }
        ctx.stroke();
      }
    }
    function sync() {
      ["roi_x", "roi_y", "roi_w", "roi_h"].forEach((n, i) => (f(n).value = box && tool === "box" ? Math.round(box[i]) : ""));
      f("points").value = tool === "trace" && pts.length >= 3 ? JSON.stringify(pts.map((p) => [Math.round(p[0]), Math.round(p[1])])) : "";
      modeInput.value = tool;
      submit.disabled = !(tool === "box" ? box && box[2] > 8 && box[3] > 8 : pts.length >= 3);
    }
    cv.addEventListener("pointerdown", (e) => {
      if (!img.naturalWidth) return;
      e.preventDefault();
      cv.setPointerCapture(e.pointerId);
      drawing = true;
      start = toImg(e);
      if (tool === "box") box = [start[0], start[1], 0, 0]; else pts = [start];
      draw();
    });
    cv.addEventListener("pointermove", (e) => {
      if (!drawing) return;
      const p = toImg(e);
      if (tool === "box") {
        box = [Math.min(start[0], p[0]), Math.min(start[1], p[1]), Math.abs(p[0] - start[0]), Math.abs(p[1] - start[1])];
      } else {
        const last = pts[pts.length - 1];
        if (Math.hypot(p[0] - last[0], p[1] - last[1]) > img.naturalWidth / 300) pts.push(p);
      }
      draw();
    });
    const end = () => { if (!drawing) return; drawing = false; draw(); sync(); };
    cv.addEventListener("pointerup", end);
    cv.addEventListener("pointercancel", end);
    root.querySelector("[data-correct-clear]").addEventListener("click", () => { box = null; pts = []; draw(); sync(); });
    root.querySelectorAll("[data-tool]").forEach((b) => b.addEventListener("click", () => {
      tool = b.dataset.tool;
      root.querySelectorAll("[data-tool]").forEach((x) => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); });
      box = null; pts = [];
      hint.textContent = hints[tool];
      submit.lastChild.textContent = tool === "trace" ? "Recalculate from my outline" : submit.dataset.boxLabel;
      draw(); sync();
    }));
    submit.dataset.boxLabel = submit.lastChild.textContent;
    form.addEventListener("submit", (e) => {
      const rerun = !!(e.submitter && e.submitter.hasAttribute("data-rerun"));
      modeInput.value = rerun ? "rerun" : tool;
      if (!rerun && submit.disabled) { e.preventDefault(); return; }
      hint.textContent = "Analysing the photo again…";
      // disable after the form data has been collected, so the request is sent once
      setTimeout(() => root.querySelectorAll("button[type=submit]").forEach((x) => (x.disabled = true)), 0);
    });
    if (img.complete) size(); else img.addEventListener("load", size);
    if (window.ResizeObserver) new ResizeObserver(size).observe(img); else window.addEventListener("resize", size);
  }

  /* Scan page: confirm a scale on a stored photo. A detected ruler/sticker only pre-places the line;
     the user checks it against the ruler, ticks the confirmation and submits. A line drawn or moved by
     hand is a manual ruler mark. px/cm is computed on the server from the line and its length. */
  function scaleTool() {
    const root = document.querySelector("[data-scale]");
    const form = root && root.querySelector("[data-scale-form]");
    if (!form) return;
    const stage = root.querySelector("[data-scale-stage]");
    const img = stage.querySelector("img");
    const cv = stage.querySelector("canvas");
    const ctx = cv.getContext("2d");
    const status = root.querySelector("[data-scale-status]");
    const note = root.querySelector("[data-scale-note]");
    const ok = root.querySelector("[data-scale-ok]");
    const submit = root.querySelector("[data-scale-submit]");
    const cmInput = root.querySelector("[data-scale-cm-input]");
    const chips = [...root.querySelectorAll("[data-scale-cm]")];
    const f = n => form.elements[n];
    let line = [], drag = -1, source = "manual-ruler";

    function size() {
      const r = img.getBoundingClientRect();
      cv.width = Math.round(r.width * devicePixelRatio); cv.height = Math.round(r.height * devicePixelRatio);
      cv.style.width = r.width + "px"; cv.style.height = r.height + "px";
      draw();
    }
    const toImg = e => {
      const r = cv.getBoundingClientRect();
      return [Math.min(Math.max(e.clientX - r.left, 0), r.width) * img.naturalWidth / r.width,
              Math.min(Math.max(e.clientY - r.top, 0), r.height) * img.naturalHeight / r.height];
    };
    const toCv = p => [p[0] * cv.width / img.naturalWidth, p[1] * cv.height / img.naturalHeight];
    function draw() {
      ctx.clearRect(0, 0, cv.width, cv.height);
      if (line.length !== 2) return;
      const [a, b] = line.map(toCv), s = devicePixelRatio;
      ctx.lineCap = "round";
      ctx.lineWidth = 6 * s; ctx.strokeStyle = "rgba(0,0,0,.55)";
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      ctx.lineWidth = 3 * s; ctx.strokeStyle = source === "manual-ruler" ? "#FFD84D" : "#7FE3FF";
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      [a, b].forEach(q => { ctx.beginPath(); ctx.arc(q[0], q[1], 8 * s, 0, Math.PI * 2); ctx.fillStyle = "rgba(255,255,255,.9)"; ctx.fill(); ctx.stroke(); });
    }
    function sync() {
      const has = line.length === 2 && Math.hypot(line[1][0] - line[0][0], line[1][1] - line[0][1]) > 4;
      ["x1", "y1", "x2", "y2"].forEach((n, i) => (f(n).value = has ? line[i >> 1][i & 1].toFixed(1) : ""));
      f("source").value = source;
      const cm = parseFloat(cmInput.value);
      chips.forEach(c => c.classList.toggle("active", +c.dataset.scaleCm === cm));
      submit.disabled = !(has && cm > 0 && ok.checked);
      if (has && cm > 0) {
        const ppc = Math.hypot(line[1][0] - line[0][0], line[1][1] - line[0][1]) / cm;
        status.textContent = `Line = ${cm} cm → ${ppc.toFixed(1)} px/cm. Check it against the ruler, tick the box and confirm.`;
      }
    }
    cv.addEventListener("pointerdown", e => {
      if (!img.naturalWidth) return;
      e.preventDefault(); cv.setPointerCapture(e.pointerId);
      const p = toImg(e), hit = 24 * img.naturalWidth / cv.getBoundingClientRect().width;
      drag = line.findIndex(q => Math.hypot(q[0] - p[0], q[1] - p[1]) < hit);
      if (drag < 0) { line = [p, p.slice()]; drag = 1; }
      source = "manual-ruler"; ok.checked = false;
      draw(); sync();
    });
    cv.addEventListener("pointermove", e => { if (drag < 0) return; line[drag] = toImg(e); draw(); sync(); });
    const end = () => { drag = -1; sync(); };
    cv.addEventListener("pointerup", end); cv.addEventListener("pointercancel", end);
    chips.forEach(c => c.addEventListener("click", () => { cmInput.value = c.dataset.scaleCm; ok.checked = false; sync(); }));
    cmInput.addEventListener("input", () => { ok.checked = false; sync(); });
    ok.addEventListener("change", sync);
    root.querySelector("[data-scale-clear]").addEventListener("click", () => { line = []; ok.checked = false; source = "manual-ruler"; draw(); sync(); status.textContent = "Drag a line along the ruler on the photo."; });
    root.querySelector("[data-scale-detect]").addEventListener("click", async e => {
      const btn = e.currentTarget;
      btn.disabled = true; status.textContent = "Looking for a ruler or calibration sticker…";
      try {
        const r = await fetch(root.dataset.detectUrl, { method: "POST", headers: { "X-CSRF-Token": csrf() } });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.error || `Detection failed (${r.status})`);
        note.hidden = false; note.innerHTML = "";
        const h = document.createElement("h4"), p = document.createElement("p");
        if (d.found) {
          note.className = "ref-panel found";
          h.textContent = d.kind === "sticker" ? "Calibration sticker detected" : "Ruler detected";
          p.textContent = `${d.note} Suggested scale: ${d.px_per_cm.toFixed(1)} px/cm. It is not applied until you confirm it.`;
          line = [d.p1, d.p2]; source = `detected-${d.kind}`; cmInput.value = d.cm; ok.checked = false;
        } else {
          note.className = "ref-panel";
          h.textContent = "No ruler or sticker found";
          p.textContent = d.message;
        }
        note.append(h, p); draw(); sync();
        if (!d.found) status.textContent = "If a ruler is visible, drag a line along it by hand.";
      } catch (err) {
        status.textContent = `Detection didn't run (${err.message}). You can drag a line along the ruler by hand.`;
      }
      btn.disabled = false;
    });
    form.addEventListener("submit", e => { if (submit.disabled) e.preventDefault(); });
    if (img.complete) size(); else img.addEventListener("load", size);
    if (window.ResizeObserver) new ResizeObserver(size).observe(img); else window.addEventListener("resize", size);
  }

  window.WoundScan = { sparkline, progressChart, progressPage, areaChart, scanEditor, aiPanel, assistant, compare, viewer, lightbox, woundsPage, photoMenus, correctTool, scaleTool };
})();


/* Date-and-time fields with AM / PM. The browser's own date-time box shows a 24-hour clock on many PCs
   ("04:00" could be morning or afternoon), so each one is shown as: date, hour 1-12, minutes, AM/PM.
   The original field stays in the form (hidden) and still sends the same YYYY-MM-DDTHH:MM value. */
(function () {
  const pad = n => String(n).padStart(2, "0");
  function box(label, cls, ph) {
    const i = document.createElement("input");
    i.type = "text"; i.inputMode = "numeric"; i.maxLength = 2; i.autocomplete = "off";
    i.className = "dt12-" + cls; i.placeholder = ph; i.setAttribute("aria-label", label);
    return i;
  }
  function upgrade(inp) {
    if (inp.dataset.dt12) return;
    inp.dataset.dt12 = "1";
    const wrap = document.createElement("span"); wrap.className = "dt12";
    const date = document.createElement("input");
    date.type = "date"; date.className = "dt12-date"; date.setAttribute("aria-label", "Date");
    if (inp.max) date.max = inp.max.slice(0, 10);
    if (inp.min) date.min = inp.min.slice(0, 10);
    date.required = inp.required;
    const hour = box("Hour, 1 to 12", "hour", "hh");
    const min = box("Minutes, 0 to 59", "min", "mm");
    const colon = document.createElement("span"); colon.className = "dt12-colon"; colon.textContent = ":"; colon.setAttribute("aria-hidden", "true");
    // AM / PM: two buttons, the chosen one is highlighted (no drop-down)
    const ampm = document.createElement("span"); ampm.className = "dt12-ampm"; ampm.setAttribute("role", "radiogroup"); ampm.setAttribute("aria-label", "AM or PM");
    const ab = {};
    ["AM", "PM"].forEach(k => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = k; b.setAttribute("role", "radio");
      b.addEventListener("click", () => { setAp(k); write(); });
      ab[k] = b; ampm.appendChild(b);
    });
    let ap = "AM";
    function setAp(k) { ap = k; ["AM", "PM"].forEach(x => { ab[x].setAttribute("aria-checked", String(x === k)); ab[x].classList.toggle("on", x === k); }); }
    wrap.append(date, hour, colon, min, ampm);
    function read() {
      const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/.exec(inp.value || "");
      if (!m) { date.value = ""; return; }
      const h24 = +m[2];
      date.value = m[1]; hour.value = String(h24 % 12 || 12); min.value = m[3]; setAp(h24 < 12 ? "AM" : "PM");
    }
    function valid() {
      const h = +hour.value, mm = +min.value;
      return /^\d{1,2}$/.test(hour.value) && h >= 1 && h <= 12 && /^\d{1,2}$/.test(min.value) && mm >= 0 && mm <= 59;
    }
    function write() {
      hour.setCustomValidity(""); min.setCustomValidity("");
      if (!date.value || !valid()) { inp.value = ""; }
      else {
        const h = +hour.value % 12 + (ap === "PM" ? 12 : 0);
        inp.value = `${date.value}T${pad(h)}:${pad(+min.value)}`;
      }
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      inp.dispatchEvent(new Event("change", { bubbles: true }));
    }
    [hour, min].forEach(el => {
      el.addEventListener("input", () => { el.value = el.value.replace(/\D/g, "").slice(0, 2); write(); });
      el.addEventListener("keydown", e => { if (e.key === "a" || e.key === "A") { e.preventDefault(); setAp("AM"); write(); } if (e.key === "p" || e.key === "P") { e.preventDefault(); setAp("PM"); write(); } });
    });
    hour.addEventListener("input", () => { if (hour.value.length === 2 || +hour.value > 1) min.focus(); });   // "4" or "11" -> on to minutes
    min.addEventListener("blur", () => { if (/^\d$/.test(min.value)) { min.value = pad(+min.value); write(); } });
    date.addEventListener("change", write); date.addEventListener("input", write);
    read();
    inp.addEventListener("ws-sync", read);
    inp.type = "hidden";
    inp.after(wrap);
    // Check the typed time and that it isn't later than now, with a plain message, before the form is sent.
    const form = inp.form;
    if (form) form.addEventListener("submit", e => {
      let msg = "", el = hour;
      if (date.value && !valid()) {
        if (!(+hour.value >= 1 && +hour.value <= 12 && /^\d{1,2}$/.test(hour.value))) msg = "Enter the hour as a number from 1 to 12.";
        else { msg = "Enter the minutes as a number from 0 to 59."; el = min; }
      } else if (inp.max) {
        const t = new Date(Date.now() + 5 * 60e3), now = `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}T${pad(t.getHours())}:${pad(t.getMinutes())}`;
        if (inp.value && inp.value > now) msg = "That time is later than now. Choose the time the photo was actually taken.";
      }
      if (msg) {
        e.preventDefault(); e.stopImmediatePropagation();
        el.setCustomValidity(msg); el.reportValidity();
        setTimeout(() => el.setCustomValidity(""), 4000);
      }
    }, true);
  }
  document.querySelectorAll('input[type="datetime-local"]').forEach(upgrade);
})();


/* Relationship: choosing "Other family member" shows a box to type the relationship in the patient's own words. */
(function () {
  document.querySelectorAll("select[data-rel-other]").forEach(sel => {
    const form = sel.closest("form"), box = form && form.querySelector(".rel-other"), input = box && box.querySelector("input");
    if (!box || !input) return;
    const sync = (focus) => {
      const other = sel.value === "Other family member";
      const inUse = !sel.closest("[hidden]");
      box.hidden = !other;
      input.required = other && inUse;
      if (other && focus && !input.value) setTimeout(() => input.focus(), 30);
    };
    sel.addEventListener("change", () => sync(true));
    sel.addEventListener("ws-rel", () => sync(false));
    sync(false);
  });
})();

/* Add a wound: "A family member" shows the name / age / relationship fields (and makes them required). */
(function () {
  document.querySelectorAll(".fam-who").forEach(box => {
    const fields = box.querySelector("[data-fam-fields]");
    if (!fields) return;
    const sync = (focus) => {
      const isNew = !!box.querySelector("[data-fam-new]:checked");
      fields.hidden = !isNew;
      ["person_name", "person_age", "person_relation"].forEach(n => { const el = fields.querySelector(`[name="${n}"]`); if (el) el.required = isNew; });
      fields.querySelectorAll("select[data-rel-other]").forEach(s => s.dispatchEvent(new Event("ws-rel")));
      if (isNew && focus) { const first = fields.querySelector("input"); if (first && !first.value) setTimeout(() => first.focus(), 30); }
    };
    // only choosing the person moves the cursor; changing a field inside (e.g. the relationship) must not
    box.addEventListener("change", e => sync(e.target.name === "person"));
    sync(false);
  });
  // ?add=1 (from "Add a family member's wound") opens the Add a wound dialog with "A family member" chosen
  const dlg = document.getElementById("addWound");
  if (dlg && new URLSearchParams(location.search).get("add") === "1" && dlg.showModal) {
    const nw = dlg.querySelector("[data-fam-new]");
    if (nw) { nw.checked = true; nw.dispatchEvent(new Event("change", { bubbles: true })); }
    dlg.showModal();
  }
})();
