/* Settings page: section navigation, live preferences (saved per control), Comfort Mode preview. */
(function () {
  "use strict";
  const root = document.getElementById("settings");
  if (!root) return;
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const html = document.documentElement;
  const csrf = ($('meta[name="csrf-token"]') || {}).content || "";
  let prefs = JSON.parse(root.dataset.prefs || "{}");
  const LABEL = {
    theme: { light: "Light", dark: "Dark", system: "System default" },
    density: { standard: "Standard", comfortable: "Comfortable", compact: "Compact" },
    text: { md: "Standard", lg: "Large", xl: "Larger", xxl: "Largest" },
  };
  const TEXT_STEPS = ["md", "lg", "xl", "xxl"];

  /* ------------------------------------------------------------ sections */
  const panels = $$("[data-panel]", root), tabs = $$("[data-tab]", root);
  const ids = panels.map(p => p.id);
  root.classList.add("js");
  function show(id, focus) {
    if (!ids.includes(id)) id = ids[0];
    panels.forEach(p => { p.hidden = p.id !== id; });
    tabs.forEach(t => {
      const on = t.dataset.tab === id;
      t.classList.toggle("on", on);
      if (on) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
    });
    if (history.replaceState) history.replaceState(null, "", "#" + id);
    if (focus) {
      const p = document.getElementById(id);
      p.focus({ preventScroll: true });
      const top = root.getBoundingClientRect().top + window.scrollY - 12;
      if (window.scrollY > top) window.scrollTo({ top, behavior: html.classList.contains("reduce-motion") ? "auto" : "smooth" });
    }
  }
  root.addEventListener("click", e => {
    const a = e.target.closest("[data-tab],[data-go]");
    if (!a) return;
    e.preventDefault();
    show(a.dataset.tab || a.dataset.go, true);
  });
  window.addEventListener("hashchange", () => show(location.hash.slice(1), false));
  show(location.hash.slice(1) || ids[0], false);
  if (location.hash && ids.includes(location.hash.slice(1))) requestAnimationFrame(() => window.scrollTo(0, 0));  // keep the page header in view

  /* ------------------------------------------------------------ save status */
  const status = $("#stSave"), statusText = $("[data-save-text]", status);
  let statusTimer;
  function setStatus(state, text) {
    status.dataset.state = state;
    statusText.textContent = text;
    clearTimeout(statusTimer);
    if (state === "saved") statusTimer = setTimeout(() => { status.dataset.state = ""; statusText.textContent = "Changes save automatically"; }, 2600);
  }

  /* ------------------------------------------------------------ saving */
  let chain = Promise.resolve();
  function save(patch, revert) {
    setStatus("saving", "Saving…");
    chain = chain.then(() => fetch("/my/settings/prefs", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf, "Accept": "application/json" },
      body: JSON.stringify(patch),
    }).then(r => r.json().then(j => ({ ok: r.ok, j }))).then(({ ok, j }) => {
      if (!ok) throw new Error(j.error || "Couldn't save that setting.");
      prefs = j.prefs;
      if (window.WoundScanTheme) WoundScanTheme.apply(j.ui);
      refresh();
      setStatus("saved", "Saved");
    }).catch(err => {
      if (revert) revert();
      setStatus("error", (err && err.message && !/fetch|network/i.test(err.message)) ? err.message : "Couldn't save. Check your connection and try again.");
    }));
    return chain;
  }

  /* switches */
  $$(".sw[data-pref]", root).forEach(sw => sw.addEventListener("click", () => {
    const field = sw.dataset.pref, on = sw.getAttribute("aria-checked") !== "true";
    setSwitch(field, on);
    if (field === "comfort") endPreview(false);
    save({ [field]: on }, () => setSwitch(field, !on));
  }));
  function setSwitch(field, on) {
    $$(`.sw[data-pref="${field}"]`, root).forEach(s => s.setAttribute("aria-checked", on ? "true" : "false"));
  }

  /* radio cards */
  $$("[data-pref-radio]", root).forEach(r => r.addEventListener("change", () => {
    if (!r.checked) return;
    const field = r.dataset.prefRadio, before = prefs[field];
    if (field === "theme" && window.WoundScanTheme) {    // instant, before the server answers
      html.setAttribute("data-theme-pref", r.value); WoundScanTheme.resolve();
    }
    if (field === "density") html.setAttribute("data-density", r.value);
    save({ [field]: r.value }, () => {
      const old = $(`[data-pref-radio="${field}"][value="${before}"]`, root);
      if (old) old.checked = true;
      if (field === "theme") { html.setAttribute("data-theme-pref", before); WoundScanTheme && WoundScanTheme.resolve(); }
      if (field === "density") html.setAttribute("data-density", before);
    });
  }));

  /* selects */
  $$("[data-pref-select]", root).forEach(sel => sel.addEventListener("change", () => {
    const field = sel.dataset.prefSelect, before = prefs[field];
    save({ [field]: sel.value }, () => { sel.value = before; });
  }));

  /* times */
  $$("[data-pref-time]", root).forEach(inp => inp.addEventListener("change", () => {
    const field = inp.dataset.prefTime, before = prefs[field] || "";
    save({ [field]: inp.value || null }, () => { inp.value = before; });
  }));
  $$("[data-clear-time]", root).forEach(b => b.addEventListener("click", () => {
    const field = b.dataset.clearTime, inp = $(`[data-pref-time="${field}"]`, root), before = inp.value;
    inp.value = "";
    save({ [field]: null }, () => { inp.value = before; });
  }));
  const clearQuiet = $("[data-clear-quiet]", root);
  if (clearQuiet) clearQuiet.addEventListener("click", () => {
    const a = $('[data-pref-time="quiet_start"]', root), b = $('[data-pref-time="quiet_end"]', root), av = a.value, bv = b.value;
    a.value = b.value = "";
    save({ quiet_start: null, quiet_end: null }, () => { a.value = av; b.value = bv; });
  });

  /* text size: preview while sliding, save when released */
  const range = $("[data-text-range]", root);
  if (range) {
    const val = () => TEXT_STEPS[+range.value] || "md";
    range.addEventListener("input", () => {
      html.setAttribute("data-text", val());
      range.setAttribute("aria-valuetext", LABEL.text[val()]);
    });
    range.addEventListener("change", () => {
      const before = prefs.text_size;
      save({ text_size: val() }, () => { range.value = TEXT_STEPS.indexOf(before); html.setAttribute("data-text", before); });
    });
  }

  /* ------------------------------------------------------------ Comfort Mode preview (not saved) */
  const tryBtn = $("[data-comfort-try]", root), bar = $("[data-comfort-bar]", root);
  let previewing = false;
  function endPreview(restore) {
    if (!previewing) return;
    previewing = false;
    bar.hidden = true;
    if (restore) html.classList.toggle("comfort", !!prefs.comfort);
  }
  if (tryBtn) tryBtn.addEventListener("click", () => {
    previewing = true;
    html.classList.add("comfort");
    bar.hidden = false;
    $("[data-comfort-keep]", bar).focus();
  });
  if (bar) {
    $("[data-comfort-keep]", bar).addEventListener("click", () => {
      endPreview(false);
      setSwitch("comfort", true);
      save({ comfort: true }, () => { setSwitch("comfort", false); html.classList.remove("comfort"); });
    });
    $("[data-comfort-cancel]", bar).addEventListener("click", () => { endPreview(true); tryBtn && tryBtn.focus(); });
  }

  /* ------------------------------------------------------------ reflect state on the page */
  function refresh() {
    const t = prefs.theme;
    const g = k => $(`[data-glance="${k}"]`, root);
    g("theme").textContent = LABEL.theme[t];
    g("comfort").textContent = prefs.comfort ? "On" : "Off";
    const snoozed = prefs.alerts_snoozed_until && new Date(prefs.alerts_snoozed_until) > new Date();
    g("alerts").textContent = !prefs.in_app_alerts ? "Off" : snoozed ? "Snoozed" : "On in the app";
    g("share").textContent = prefs.share_ai_records ? "Can read my records" : "General answers only";
    const src = $(`.th-card input[value="${t}"] ~ .th-foot .th-ic svg`, root);
    const gl = $("[data-glance-ic]", root);
    if (src && gl) gl.innerHTML = src.outerHTML;
    $$('[data-sum="appearance"]', root).forEach(el => { el.textContent = `${LABEL.theme[t]} · ${LABEL.density[prefs.density]} layout`; });
    $$('[data-sum="text"]', root).forEach(el => { el.textContent = `${LABEL.text[prefs.text_size]} text${prefs.comfort ? " · Comfort Mode on" : ""}`; });
    $$('[data-sum="rtime"]', root).forEach(el => { el.textContent = prefs.reminder_time || "Not set"; });
    const card = $("[data-comfort-card]", root);
    if (card) {
      card.classList.toggle("on", !!prefs.comfort);
      $("[data-comfort-label]", card).textContent = prefs.comfort ? "Comfort Mode is on" : "Turn on Comfort Mode";
      if (tryBtn) tryBtn.hidden = !!prefs.comfort;
    }
    const tsNote = $("[data-ts-note]", root);
    if (tsNote) tsNote.hidden = !prefs.comfort;
    $$("[data-needs-alerts]", root).forEach(el => el.classList.toggle("is-off", !prefs.in_app_alerts));
    systemNote();
  }
  function systemNote() {
    const note = $("[data-system-note]", root);
    if (!note) return;
    note.hidden = prefs.theme !== "system";
    $("[data-system-now]", note).textContent = html.getAttribute("data-theme") === "dark" ? "Dark" : "Light";
  }
  document.addEventListener("ws:themechange", systemNote);
  refresh();
})();
