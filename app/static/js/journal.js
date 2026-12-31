/* Daily Wound Journal: check-in form (voice input, optional recording, prompts, care note) and the pain trend chart.
   Speech is turned into text by the browser's own speech service; audio is recorded only after the patient ticks the
   consent box and presses Record, and is uploaded only when the entry is saved. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const SPEECH = { en: "en-IN", ta: "ta-IN", te: "te-IN", kn: "kn-IN" };
  const NAMES = { en: "English", ta: "Tamil", te: "Telugu", kn: "Kannada" };

  const form = $("#jrForm");
  if (form) initForm(form);
  const painData = $("#painData");
  if (painData) initChart(JSON.parse(painData.textContent));

  const ask = (title, message, ok, danger) => window.WSConfirm ? window.WSConfirm({ title, message, ok, danger })
    : Promise.resolve(window.confirm([title, message].filter(Boolean).join("\n\n")));
  function initForm(form) {
    /* ---- wound change on a new entry reloads the photo list for that wound */
    const wsel = $("#jrWoundSel");
    if (form.dataset.new === "1" && wsel) wsel.addEventListener("change", () => {
      const go = () => { location.href = form.dataset.newUrl + "?wound=" + wsel.value; };
      if (!formTouched()) return go();
      ask("Switch wound?", "What you have typed so far on this page will be cleared.", "Switch wound", false)
        .then(yes => { if (yes) go(); else wsel.value = wsel.dataset.prev || wsel.value; });
    });
    if (wsel) wsel.dataset.prev = wsel.value;
    let touched = false;
    form.addEventListener("input", () => { touched = true; });
    function formTouched() { return touched; }

    /* ---- writing prompts */
    $$("[data-prompt]").forEach(b => b.addEventListener("click", () => {
      const ta = $("#f_observation");
      ta.value = (ta.value ? ta.value.replace(/\s*$/, "\n\n") : "") + b.dataset.prompt + " ";
      ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
    }));

    /* ---- neutral care note for concerning patient-reported items */
    const care = $("#jrCare"), careItems = $("#jrCareItems");
    const watch = { redness: "redness", swelling: "swelling", discharge: "discharge", odour: "unusual odour", bleeding: "bleeding" };
    function updateCare() {
      const items = [];
      const pain = form.querySelector("input[name=pain]:checked");
      if (pain && pain.value !== "" && +pain.value >= 7) items.push(`pain ${pain.value}/10`);
      Object.entries(watch).forEach(([k, label]) => {
        const v = form.querySelector(`input[name=${k}]:checked`);
        if (v && (v.value === "present" || v.value === "increased")) items.push(label + (v.value === "increased" ? " (more than before)" : ""));
      });
      const d = form.querySelector("input[name=discomfort]:checked");
      if (d && d.value === "severe") items.push("severe discomfort");
      care.hidden = !items.length; careItems.textContent = items.join(", ");
    }
    form.addEventListener("change", updateCare); updateCare();

    /* ---- take a new photo: save first, then open the upload page */
    const take = $("#jrTakePhoto");
    if (take) take.addEventListener("click", () => {
      form.elements.then_upload.value = "1";
      if (form.reportValidity()) form.submit(); else form.elements.then_upload.value = "0";
    });

    /* ---- remove a saved recording */
    const rm = $("#jrRemoveAudio");
    if (rm) rm.addEventListener("click", async () => {
      if (!await ask("Remove the voice recording?", "The saved recording will be removed when you save this entry.", "Remove", true)) return;
      form.elements.remove_audio.value = "1"; $("#jrSavedAudio").innerHTML = "<b>The recording will be removed when you save.</b>";
    });

    /* ---- double submit guard */
    form.addEventListener("submit", e => {
      if (form.dataset.sending) { e.preventDefault(); return; }
      form.dataset.sending = "1";
      setTimeout(() => { delete form.dataset.sending; }, 8000);
    });

    initSpeech(form);
    initRecorder(form);
    if (form.dataset.voice === "1") {
      $("#jrVoice").scrollIntoView({ behavior: "instant", block: "start" });
      const b = $("#jrVoice"); b.classList.add("flash");
    }
  }

  /* ---------------------------------------------------------------- speech to text */
  function initSpeech(form) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    const lang = $("#jrLang"), box = $("#jrListening"), boxText = $("#jrListeningText"), msg = $("#jrVoiceMsg");
    let recog = null, activeBtn = null;
    const say = (t, kind = "") => { msg.textContent = t; msg.className = "jr-voice-msg " + kind; msg.hidden = !t; };
    if (!SR) {
      say("Voice typing isn't available in this browser. You can still type. For voice typing use Google Chrome or Microsoft Edge on a computer or Android phone, or Safari on iPhone.", "warn");
      $$("[data-mic]").forEach(b => { b.disabled = true; b.title = "Voice typing isn't available in this browser"; });
      return;
    }
    function stop() { if (recog) { try { recog.stop(); } catch (e) { /* ignore */ } } }
    $("#jrListenStop").addEventListener("click", stop);
    $$("[data-mic]").forEach(btn => btn.addEventListener("click", () => {
      if (recog) { const same = activeBtn === btn; stop(); if (same) return; }
      const target = document.getElementById(btn.dataset.mic);
      const details = target.closest("details"); if (details) details.open = true;
      const lg = lang.value in SPEECH ? lang.value : "en";
      const r = new SR();
      r.lang = SPEECH[lg]; r.interimResults = true; r.continuous = true; r.maxAlternatives = 1;
      const base = target.value ? target.value.replace(/\s*$/, " ") : "";
      let finalText = "", got = false, failed = false;
      r.onstart = () => {
        activeBtn = btn; btn.classList.add("on"); btn.setAttribute("aria-pressed", "true");
        box.hidden = false; boxText.textContent = `Listening in ${NAMES[lg]}… speak now, then press Stop.`;
        say("");
      };
      r.onresult = ev => {
        let interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const t = ev.results[i][0].transcript;
          if (ev.results[i].isFinal) finalText += t + " "; else interim += t;
        }
        if (!(finalText + interim).trim()) return;
        got = true; target.value = (base + finalText + interim).replace(/[ \t]+/g, " ").trimStart();
        if (target.maxLength > 0 && target.value.length > target.maxLength) target.value = target.value.slice(0, target.maxLength);
      };
      r.onerror = ev => {
        failed = true;
        const why = {
          "not-allowed": "Microphone access is blocked. Allow the microphone for this site (the icon in the address bar), then press Speak again.",
          "service-not-allowed": `Voice typing in ${NAMES[lg]} isn't available in this browser. Please type instead.`,
          "no-speech": "I didn't hear anything. Press Speak and talk close to the microphone.",
          "audio-capture": "No microphone was found. Check that one is connected.",
          "network": "Voice typing needs an internet connection (it uses your browser's speech service). You can type instead.",
          "language-not-supported": `This browser can't recognise ${NAMES[lg]} speech. Please type, or try Google Chrome.`,
          "aborted": null,
        }[ev.error];
        if (why !== null) say(why || `Voice typing stopped (${ev.error}).`, "warn");
      };
      r.onend = () => {
        recog = null; btn.classList.remove("on"); btn.setAttribute("aria-pressed", "false"); box.hidden = true; activeBtn = null;
        target.value = target.value.trim();
        if (got) {
          form.elements.voice_used.value = "1"; form.elements.voice_lang.value = lg;
          target.dispatchEvent(new Event("input", { bubbles: true }));
          target.focus();
          say("Please read the text and correct anything that was misheard before saving.", "ok");
        } else if (!failed) say(`No words were recognised in ${NAMES[lg]}. Press Speak and talk clearly, close to the microphone.`, "warn");
      };
      try { r.start(); recog = r; } catch (e) { say("Voice typing couldn't start. Please try again.", "warn"); }
    }));
  }

  /* ---------------------------------------------------------------- optional voice recording */
  function initRecorder(form) {
    const consent = $("#jrConsent"), rec = $("#jrRecBtn"), time = $("#jrRecTime"), prev = $("#jrRecPreview"),
          discard = $("#jrRecDiscard"), msg = $("#jrRecMsg"), file = $("#jrAudioFile");
    if (!rec) return;
    const can = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
    if (!can) { msg.textContent = "Voice recording isn't supported in this browser. You can still use voice typing or type your entry."; consent.disabled = true; return; }
    let mr = null, chunks = [], stream = null, t0 = 0, timer = null, url = null;
    consent.addEventListener("change", () => { rec.disabled = !consent.checked; if (!consent.checked) clear(); });
    const fmt = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    function clear() {
      if (url) URL.revokeObjectURL(url); url = null;
      prev.hidden = true; prev.removeAttribute("src"); discard.hidden = true; time.textContent = "0:00";
      file.value = ""; form.elements.audio_seconds.value = "";
    }
    discard.addEventListener("click", () => { clear(); msg.textContent = "Recording discarded. Nothing will be saved."; });
    rec.addEventListener("click", async () => {
      if (mr && mr.state === "recording") { mr.stop(); return; }
      if (!consent.checked) return;
      clear();
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
      catch (e) {
        msg.textContent = e && e.name === "NotAllowedError" ? "Microphone access was not allowed, so nothing was recorded. Allow the microphone for this site to record."
                                                            : "No microphone could be used, so nothing was recorded.";
        return;
      }
      const types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
      const type = types.find(t => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || "";
      mr = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      chunks = [];
      mr.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
      mr.onstop = () => {
        clearInterval(timer); stream.getTracks().forEach(t => t.stop());
        rec.classList.remove("on"); rec.querySelector("span").textContent = "Record again";
        const secs = Math.max(1, Math.round((Date.now() - t0) / 1000));
        const mime = (mr.mimeType || type || "audio/webm").split(";")[0];
        const blob = new Blob(chunks, { type: mime });
        if (blob.size < 200) { msg.textContent = "Nothing was recorded. Please try again."; return; }
        if (blob.size > 10 * 1024 * 1024) { msg.textContent = "That recording is too long to save (10 MB maximum). Please record a shorter note."; return; }
        url = URL.createObjectURL(blob); prev.src = url; prev.hidden = false; discard.hidden = false;
        const ext = { "audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a" }[mime] || "webm";
        try {
          const dt = new DataTransfer(); dt.items.add(new File([blob], `voice-note.${ext}`, { type: mime })); file.files = dt.files;
          form.elements.audio_seconds.value = secs;
          msg.textContent = `Recorded ${fmt(secs)}. Listen to it above. It is saved only when you save the entry.`;
        } catch (e) { msg.textContent = "This browser can't attach the recording to the form. Please use voice typing instead."; }
      };
      mr.start(250); t0 = Date.now();
      rec.classList.add("on"); rec.querySelector("span").textContent = "Stop recording";
      msg.textContent = "Recording… press Stop recording when you have finished.";
      timer = setInterval(() => {
        const s = Math.round((Date.now() - t0) / 1000); time.textContent = fmt(s);
        if (s >= 300) mr.stop(); // 5-minute limit
      }, 500);
    });
  }

  /* ---------------------------------------------------------------- pain trend chart */
  function initChart(D) {
    const host = $("#painChart"), detail = $("#painDetail");
    if (!host || !D.points.length) return;
    const NS = "http://www.w3.org/2000/svg";
    const el = (tag, a, p) => { const n = document.createElementNS(NS, tag); Object.entries(a || {}).forEach(([k, v]) => n.setAttribute(k, v)); if (p) p.appendChild(n); return n; };
    const t = iso => Date.parse(iso.length <= 10 ? iso + "T12:00:00" : iso);
    const day = iso => Math.floor(Date.parse(iso.slice(0, 10) + "T00:00:00Z") / 864e5);
    const tok = (n, f) => (window.WoundScanTheme ? WoundScanTheme.color(n, f) : f);
    const palette = () => ({ line: tok("--accent-700", "#C96B45"), dot: tok("--accent-600", "#E58A52"), grid: tok("--line-2", "#F1E8DF"),
                             axis: tok("--line", "#E9DED4"), photo: tok("--mint", "#63978A"), bg: tok("--surface", "#FFFDFB") });
    let C = palette();
    function draw() {
      C = palette();
      host.innerHTML = "";
      const W = Math.max(host.clientWidth, 300), H = 280, L = 40, R = 14, T = 14, B = 52;
      let lo = Math.min(...D.points.map(p => t(p.at)), ...D.photos.map(p => t(p.date)));
      let hi = Math.max(...D.points.map(p => t(p.at)), ...D.photos.map(p => t(p.date)));
      if (hi - lo < 6 * 864e5) { const m = (hi + lo) / 2; lo = m - 3 * 864e5; hi = m + 3 * 864e5; }
      const pad = (hi - lo) * 0.04; lo -= pad; hi += pad;
      const x = v => L + (v - lo) / (hi - lo) * (W - L - R), y = v => T + (10 - v) / 10 * (H - T - B);
      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "jr-svg" }, host);
      [0, 2, 4, 6, 8, 10].forEach(v => {
        el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: C.grid }, svg);
        const tx = el("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", class: "jr-ax" }, svg); tx.textContent = v;
      });
      const ty = el("text", { x: 12, y: T + (H - T - B) / 2, class: "jr-ax", transform: `rotate(-90 12 ${T + (H - T - B) / 2})`, "text-anchor": "middle" }, svg); ty.textContent = "Pain (0–10)";
      // date ticks
      const n = W < 520 ? 4 : 7;
      for (let i = 0; i <= n; i++) {
        const v = lo + (hi - lo) * i / n, X = x(v);
        el("line", { x1: X, x2: X, y1: T, y2: H - B, stroke: C.grid }, svg);
        const tx = el("text", { x: X, y: H - B + 18, "text-anchor": "middle", class: "jr-ax" }, svg);
        tx.textContent = new Date(v).toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
      }
      el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, stroke: C.axis }, svg);
      // photo markers under the axis
      D.photos.forEach(p => {
        const X = x(t(p.date)), Y = H - B + 32;
        const a = el("a", { href: p.url }, svg);
        const r = el("rect", { x: X - 4, y: Y - 4, width: 8, height: 8, rx: 2, fill: p.measured ? C.photo : C.bg, stroke: C.photo, "stroke-width": 1.5, class: "jr-mk" }, a);
        const ti = document.createElementNS(NS, "title"); ti.textContent = `Wound photo ${p.date}${p.measured ? " (measured)" : ""}`; r.appendChild(ti);
      });
      // line segments only between entries on consecutive days (a gap means no entry, not zero)
      const pts = D.points;
      for (let i = 1; i < pts.length; i++) {
        const gapDays = day(pts[i].date) - day(pts[i - 1].date);
        const attrs = { x1: x(t(pts[i - 1].at)), y1: y(pts[i - 1].pain), x2: x(t(pts[i].at)), y2: y(pts[i].pain), "stroke-width": 2 };
        if (gapDays <= 1) el("line", { ...attrs, stroke: C.line }, svg);
        else el("line", { ...attrs, stroke: C.axis, "stroke-dasharray": "2 5" }, svg);
      }
      pts.forEach(p => {
        const c = el("circle", { cx: x(t(p.at)), cy: y(p.pain), r: 6, fill: C.dot, stroke: C.bg, "stroke-width": 2, tabindex: 0, role: "button", class: "jr-mk",
                                 "aria-label": `Pain ${p.pain} out of 10 on ${p.date}${p.wound ? ", " + p.wound : ""}` }, svg);
        const ti = document.createElementNS(NS, "title"); ti.textContent = `${p.date}: pain ${p.pain}/10`; c.appendChild(ti);
        const go = () => { $$(".jr-mk.sel", host).forEach(n => n.classList.remove("sel")); c.classList.add("sel"); show(p); };
        c.addEventListener("click", go);
        c.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      });
    }
    async function show(p) {
      detail.innerHTML = `<span class="jr-d-cat">Journal entry · patient-reported</span><b>${esc(p.date)}</b><p>Pain <b>${p.pain}/10</b>${p.desc ? " · " + esc(p.desc) : ""}</p><p class="muted">Loading…</p>`;
      try {
        const r = await fetch(`/my/journal/api/entry/${p.id}`, { credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!r.ok) throw new Error();
        const e = await r.json();
        detail.innerHTML = `<span class="jr-d-cat">Journal entry · patient-reported</span><b>${esc(e.title || "Daily check-in")}</b>
          <p>${esc(e.date)}${e.time ? " " + esc(e.time) : ""} · ${esc(e.wound)}</p><p>Pain <b>${e.pain}/10</b>${e.pain_desc ? " · " + esc(e.pain_desc) : ""}</p>
          ${e.discomfort ? `<p>Discomfort: ${esc(e.discomfort)}</p>` : ""}
          ${e.reported.length ? `<p>${e.reported.map(esc).join("<br>")}</p>` : ""}
          ${e.observation ? `<p class="jr-d-obs">${esc(e.observation.slice(0, 240))}${e.observation.length > 240 ? "…" : ""}</p>` : ""}
          <p class="muted">${e.photos} photo(s)${e.voice ? " · voice" : ""}</p><a class="btn small ghost" href="${esc(e.url)}">Open entry</a>`;
      } catch (err) { detail.innerHTML += `<p class="muted">Couldn't load the entry. <a href="${esc(p.url)}">Open it</a>.</p>`; }
    }
    let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(draw, 120); });
    document.addEventListener("ws:themechange", () => draw());
    draw();
  }
})();
