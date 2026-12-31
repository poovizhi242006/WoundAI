/* Care Reminders panel: tabs, reminder form (with conflict check before saving), activity details (done, snooze,
   reschedule, cancel this time, history), interactive calendar, filters, care journey, read-aloud and voice input.
   Everything shown comes from the server (the patient's saved reminders); every change is a form POST the patient made.
   Voice: the browser's own speech services. WoundScan AI does not record or store audio. */
(function () {
  "use strict";
  const root = document.getElementById("cr");
  const dataEl = document.getElementById("crData");
  if (!root || !dataEl) return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const D = JSON.parse(dataEl.textContent);
  const REMS = JSON.parse(($("#crRems") || { textContent: "{}" }).textContent);
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const HERE = location.pathname;
  const TODAY = D.today;
  const parse = iso => { const [y, m, d] = iso.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d); };
  const iso = dt => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  const addDays = (dt, n) => { const x = new Date(dt); x.setDate(x.getDate() + n); return x; };
  const fmt = (isoS, o) => parse(isoS).toLocaleDateString("en-GB", o || { weekday: "short", day: "2-digit", month: "short" });
  const icoTpl = $("#crIcons");
  const ico = name => { const el = icoTpl && icoTpl.content.querySelector(`[data-i="${name}"]`); return el ? el.innerHTML : ""; };
  const STATE_ICON = { done: "check-circle", snoozed: "clock", upcoming: "calendar", today: "clock", due: "alarm", awaiting: "info", cancelled: "x", event: "history" };
  const actUrl = rid => $("#actUrl").innerHTML.trim().replace("/0/", `/${rid}/`);
  const nextUrl = () => HERE + (location.hash || "");

  /* server clock (patient timezone) vs this device: keep countdowns in the patient's time */
  const skew = new Date(D.now).getTime() - Date.now();
  const nowP = () => new Date(Date.now() + skew);

  /* ================================================================ tabs */
  const tabs = $$("[data-tab]");
  function showTab(key, focus) {
    if (!tabs.some(t => t.dataset.tab === key)) key = "today";
    tabs.forEach(t => {
      const on = t.dataset.tab === key;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      const pane = document.getElementById("pane-" + t.dataset.tab);
      if (pane) pane.hidden = !on;
    });
    if (key === "calendar") renderCal();
    if (key === "journey") renderJourney();
    if (focus) { const p = document.getElementById("pane-" + key); if (p) p.focus({ preventScroll: true }); }
  }
  tabs.forEach(t => t.addEventListener("click", () => { history.replaceState(null, "", "#" + t.dataset.tab); showTab(t.dataset.tab); }));
  const tablist = $(".cr-tabs");
  if (tablist) tablist.addEventListener("keydown", e => {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0 || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const n = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    tabs[n].focus(); tabs[n].click();
  });

  /* ================================================================ generic dialog behaviour */
  document.addEventListener("click", e => {
    const c = e.target.closest("[data-close]");
    if (c && c.closest("dialog")) c.closest("dialog").close();
  });
  $$(".cr-dlg").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));

  /* ================================================================ reminder form */
  const dlgRem = $("#dlgRem");
  const form = dlgRem && $("[data-rem-form]", dlgRem);
  const SAFE_KINDS = ["medication", "dressing", "cleaning"];
  let confirmed = false;

  function setKind(k) {
    const r = $$('input[name="kind"]', form).find(x => x.value === k) || $$('input[name="kind"]', form)[0];
    r.checked = true;
    syncForm();
  }
  function syncForm() {
    const rep = form.elements.repeat.value;
    $('[data-rep="interval"]', form).hidden = rep !== "interval";
    $('[data-rep="weekly"]', form).hidden = rep !== "weekly";
    $('[data-rep="end"]', form).hidden = rep === "none";
    const kind = (form.querySelector('input[name="kind"]:checked') || {}).value;
    $("[data-safe-note]", form).hidden = !SAFE_KINDS.includes(kind);
    const due = form.elements.due_on.value, t = form.elements.due_time.value;
    let h = "";
    if (due) {
      const when = fmt(due, { weekday: "long", day: "numeric", month: "long" }) + (t ? ` at ${t}` : "");
      if (rep === "none") h = `Once, on ${when}.`;
      else if (rep === "daily") h = `Every day from ${when}.`;
      else if (rep === "interval") h = `Every ${form.elements.repeat_every.value || 2} days from ${when}.`;
      else if (rep === "monthly") h = `Every month on day ${parse(due).getDate()}, from ${when}.`;
      else {
        const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
        const days = $$('input[name="repeat_days"]:checked', form).map(x => names[+x.value]);
        h = `Weekly on ${days.length ? days.join(", ") : names[(parse(due).getDay() + 6) % 7]}, from ${when}.`;
      }
      if (rep !== "none" && form.elements.end_on.value) h = h.replace(/\.$/, ` until ${fmt(form.elements.end_on.value, { day: "numeric", month: "long", year: "numeric" })}.`);
    }
    $("[data-rep-hint]", form).textContent = h;
  }
  function openNew(dateIso) {
    form.reset();
    form.action = form.dataset.create;
    form.elements.rid.value = "";
    form.elements.next.value = nextUrl();
    form.elements.due_on.value = dateIso || TODAY;
    $("[data-dlg-title]", dlgRem).textContent = "New reminder";
    $("[data-save] span", form).textContent = "Save reminder";
    setKind("medication");
    resetConflict();
    dlgRem.showModal();
    form.elements.title.focus();
  }
  function openEdit(rid) {
    const r = REMS[rid];
    if (!r) return;
    form.reset();
    form.action = form.dataset.editBase.replace("/0/", `/${rid}/`);
    form.elements.rid.value = rid;
    form.elements.next.value = nextUrl();
    ["title", "description", "due_on", "due_time", "repeat", "repeat_every", "end_on", "notes"].forEach(k => { form.elements[k].value = r[k] == null ? "" : r[k]; });
    form.elements.wound_id.value = r.wound_id || "";
    $$('input[name="repeat_days"]', form).forEach(x => { x.checked = (r.repeat_days || []).includes(+x.value); });
    $$('input[name="source"]', form).forEach(x => { x.checked = x.value === (r.source || "self"); });
    form.elements.notify.checked = r.notify;
    $("[data-dlg-title]", dlgRem).textContent = "Edit reminder";
    $("[data-save] span", form).textContent = "Save changes";
    setKind(r.kind);
    resetConflict();
    dlgRem.showModal();
    form.elements.title.focus();
  }
  function resetConflict() { confirmed = false; $("[data-conflict]", form).hidden = true; $("[data-form-err]", form).hidden = true; }
  if (form) {
    form.addEventListener("change", e => { syncForm(); if (["due_on", "due_time", "repeat", "repeat_days", "repeat_every", "end_on"].includes(e.target.name)) confirmed = false; });
    form.addEventListener("input", e => { if (e.target.name === "repeat_every") syncForm(); });
    form.addEventListener("submit", e => {
      e.preventDefault();
      const err = $("[data-form-err]", form);
      const msg = !form.elements.title.value.trim() ? "Give the reminder a title." : !form.elements.due_on.value ? "Choose a date."
        : (form.elements.repeat.value !== "none" && form.elements.end_on.value && form.elements.end_on.value < form.elements.due_on.value) ? "The end date can't be before the start date." : "";
      if (msg) { err.textContent = msg; err.hidden = false; return; }
      err.hidden = true;
      const save = $("[data-save]", form);
      if (confirmed || !form.elements.due_time.value) { save.disabled = true; form.submit(); return; }
      save.disabled = true;
      fetch(form.dataset.check, { method: "POST", body: new FormData(form), credentials: "same-origin", headers: { "X-CSRF-Token": csrf, Accept: "application/json" } })
        .then(r => r.json()).then(j => {
          save.disabled = false;
          if (j.conflicts && j.conflicts.length) {
            $("[data-conflict-list]", form).innerHTML = j.conflicts.map(c =>
              `<li><b>${esc(c.time)}</b> ${esc(c.title)} <small>(${esc(c.kind_label)}${c.wound ? " · " + esc(c.wound) : ""})</small><br><small>${esc(c.date_label)}${c.days > 1 ? ` and ${c.days - 1} more day${c.days > 2 ? "s" : ""} in the next 30 days` : ""}</small></li>`).join("");
            const box = $("[data-conflict]", form);
            box.hidden = false;
            box.scrollIntoView({ block: "nearest", behavior: "smooth" });
            $("[data-conflict-ok]", form).focus();
          } else { save.disabled = true; form.submit(); }
        }).catch(() => { save.disabled = true; form.submit(); });  // the server checks the fields again
    });
    $("[data-conflict-ok]", form).addEventListener("click", () => { confirmed = true; $("[data-save]", form).disabled = true; form.submit(); });
    $("[data-conflict-fix]", form).addEventListener("click", () => { $("[data-conflict]", form).hidden = true; form.elements.due_time.focus(); });
  }
  document.addEventListener("click", e => {
    const n = e.target.closest("[data-new]");
    if (n && form) { openNew(n.dataset.date); return; }
    const ed = e.target.closest("[data-edit-rem]");
    if (ed && form) { const d = ed.closest("dialog"); if (d) d.close(); openEdit(ed.dataset.editRem); }
  });

  /* ================================================================ activity details */
  const dlgOcc = $("#dlgOcc");
  const actForm = $("#actForm");
  function submitAct(o, action) {
    actForm.action = actUrl(o.rid);
    actForm.elements.next.value = nextUrl();
    actForm.elements.occ.value = o.key;
    actForm.elements.action.value = action;
    actForm.submit();
  }
  function pill(o) {
    const st = o.state || "event";
    return `<span class="cr-st st-${st}">${ico(STATE_ICON[st] || "info")}${esc(o.label)}</span>` +
      (o.moved ? ` <span class="cr-st st-moved">${ico("refresh")}Rescheduled</span>` : "");
  }
  const catChip = o => `<span class="cr-cat cat-${esc(o.family)}">${ico(o.icon)}${esc(o.kind_label)}</span>`;
  const whenTxt = (on, t) => fmt(on, { weekday: "long", day: "numeric", month: "long", year: "numeric" }) + (t ? ` at ${t}` : " · any time");
  function openOcc(o, focus) {
    if (!dlgOcc) return;
    $("[data-o-ic]", dlgOcc).className = `mw-stat-ic cat-${o.family}`;
    $("[data-o-ic]", dlgOcc).innerHTML = ico(o.icon);
    $("[data-o-title]", dlgOcc).textContent = o.title;
    $("[data-o-sub]", dlgOcc).textContent = [o.kind_label, o.wound || "Not linked to a wound"].join(" · ");
    $("[data-o-chips]", dlgOcc).innerHTML = pill(o) + (o.repeats ? ` <span class="cr-tag">${ico("refresh")}${esc(o.repeat_label)}</span>` : "") +
      (o.lifecycle !== "active" ? ` <span class="cr-tag">${o.lifecycle === "paused" ? "Reminder paused" : "Reminder cancelled"}</span>` : "");
    const rows = [["Scheduled", whenTxt(o.orig_on, o.orig_time)]];
    if (o.moved) rows.push(["Moved to", whenTxt(o.on, o.time)]);
    if (o.remaining && !["done", "cancelled"].includes(o.state)) rows.push(["Timing", o.remaining]);
    if (o.done_at) rows.push(["Marked done", new Date(o.done_at).toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })]);
    if (o.state === "snoozed" && o.snoozed_until) rows.push(["Snoozed until", new Date(o.snoozed_until).toLocaleString("en-GB", { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })]);
    rows.push(["Wound", (o.wound || "Not linked") + (o.wound_healed ? " (healed)" : "")]);
    rows.push(["Schedule from", o.source === "care_team" ? "My care team's instructions (entered by me)" : "My own reminder"]);
    if (o.description) rows.push(["Description", o.description]);
    if (o.notes) rows.push(["Notes", o.notes]);
    $("[data-o-dl]", dlgOcc).innerHTML = rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
    const open = !["done", "cancelled"].includes(o.state);
    const main = [];
    if (o.state === "done") main.push(`<button type="button" class="btn" data-act="undone">${ico("refresh")}Not done</button>`);
    else if (o.state !== "cancelled") main.push(`<button type="button" class="btn primary" data-act="done">${ico("check")}Mark done</button>`);
    if (o.state === "cancelled" && o.lifecycle !== "cancelled") main.push(`<button type="button" class="btn" data-act="unskip">${ico("refresh")}Restore</button>`);
    if (open) main.push(`<button type="button" class="btn ghost" data-act="skip">${ico("x")}${o.repeats ? "Skip this time" : "Cancel"}</button>`);
    if (o.state === "snoozed") main.push(`<button type="button" class="btn ghost" data-act="unsnooze">${ico("clock")}Unsnooze</button>`);
    main.push(`<button type="button" class="btn ghost" data-edit-rem="${o.rid}">${ico("edit")}Edit reminder</button>`);
    main.push(`<button type="button" class="btn ghost" data-speak-this>${ico("volume")}Read aloud</button>`);
    $("[data-o-main]", dlgOcc).innerHTML = main.join("");
    $$("[data-o-main] [data-act]", dlgOcc).forEach(b => b.addEventListener("click", async () => {
      const a = b.dataset.act;
      if (a === "skip") {
        const title = o.repeats ? `Cancel “${o.title}” for ${fmt(o.on)} only?` : `Cancel “${o.title}”?`;
        const message = o.repeats ? "The rest of the schedule stays." : "Its history is kept.";
        const yes = window.WSConfirm ? await window.WSConfirm({ title, message, ok: "Yes, cancel it", danger: false })
          : window.confirm(`${title} ${message}`);
        if (!yes) return;
      }
      submitAct(o, a);
    }));
    $("[data-speak-this]", dlgOcc).addEventListener("click", () => speakOcc(o));
    ["snooze", "reschedule"].forEach(k => {
      const f = $(`[data-o-form="${k}"]`, dlgOcc);
      f.hidden = !open || (k === "snooze" && o.lifecycle !== "active");
      f.action = actUrl(o.rid);
      f.elements.next.value = nextUrl();
      f.elements.occ.value = o.key;
    });
    const rf = $('[data-o-form="reschedule"]', dlgOcc);
    rf.elements.on.value = o.on < TODAY ? TODAY : o.on;
    rf.elements.on.min = TODAY;
    rf.elements.time.value = o.time || "";
    $("[data-o-resched-hint]", dlgOcc).textContent = o.repeats
      ? "Only this activity moves. The rest of the repeating schedule stays the same, and the original time is kept in the history."
      : "The reminder moves to the new time (no copy is made). The original schedule is kept in the history.";
    const sf = $('[data-o-form="snooze"]', dlgOcc);
    const n = nowP();
    const local = d => `${iso(d)}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    sf.elements.until.min = local(n);
    sf.elements.until.max = local(addDays(n, 7));
    sf.elements.until.value = "";
    const hist = $("[data-o-hist]", dlgOcc);
    hist.innerHTML = '<li class="muted">Loading…</li>';
    fetch($("#histUrl").innerHTML.trim().replace("/0/", `/${o.rid}/`) + "?occ=" + encodeURIComponent(o.key), { credentials: "same-origin" })
      .then(r => r.json()).then(j => {
        hist.innerHTML = j.events.length ? j.events.map(ev => `<li><b>${esc(ev.label)}</b><small>${esc(ev.at)}</small>${ev.detail ? `<p>${esc(ev.detail)}</p>` : ""}</li>`).join("")
          : '<li class="muted">No changes recorded yet.</li>';
      }).catch(() => { hist.innerHTML = '<li class="muted">History could not be loaded.</li>'; });
    dlgOcc.showModal();
    const target = focus && $(`[data-o-form="${focus}"]`, dlgOcc);
    if (target && !target.hidden) { target.scrollIntoView({ block: "start" }); const f = $("button, input[type=date]", target); if (f) f.focus(); }
  }
  if (dlgOcc) {
    const sf = $('[data-o-form="snooze"]', dlgOcc);
    sf.addEventListener("submit", e => {
      const viaCustom = e.submitter && e.submitter.hasAttribute("data-until-go");
      if (viaCustom && !sf.elements.until.value) { e.preventDefault(); sf.elements.until.focus(); return; }
      if (!viaCustom) sf.elements.until.value = "";
    });
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-open-occ]");
    if (b && b.dataset.occ) { openOcc(JSON.parse(b.dataset.occ), b.dataset.focus); }
  });

  /* reminder history */
  const dlgHist = $("#dlgHist");
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-history]");
    if (!b || !dlgHist) return;
    const list = $("[data-h-list]", dlgHist);
    list.innerHTML = '<li class="muted">Loading…</li>';
    dlgHist.showModal();
    fetch($("#histUrl").innerHTML.trim().replace("/0/", `/${b.dataset.history}/`), { credentials: "same-origin" }).then(r => r.json()).then(j => {
      $("[data-h-title]", dlgHist).textContent = j.title;
      $("[data-h-sub]", dlgHist).textContent = j.schedule;
      list.innerHTML = j.events.length ? j.events.map(ev => `<li><b>${esc(ev.label)}</b><small>${esc(ev.at)}${ev.occ ? " · activity of " + esc(fmt(ev.occ)) : ""}</small>${ev.detail ? `<p>${esc(ev.detail)}</p>` : ""}</li>`).join("")
        : '<li class="muted">No changes recorded yet.</li>';
    }).catch(() => { list.innerHTML = '<li class="muted">History could not be loaded.</li>'; });
  });

  /* ================================================================ countdowns */
  function tick() {
    $$("[data-count]").forEach(el => {
      const at = new Date(el.dataset.count), n = nowP();
      if (el.dataset.untimed === "1") return;
      let m = Math.round((at - n) / 60000);
      if (m < 0) { el.textContent = "due now"; return; }
      if (m < 60) { el.textContent = `in ${m} min`; return; }
      const h = Math.floor(m / 60); m %= 60;
      el.textContent = h < 24 ? `in ${h} h${m ? " " + m + " min" : ""}` : `in ${Math.round(h / 24)} day${Math.round(h / 24) === 1 ? "" : "s"}`;
    });
  }
  tick(); setInterval(tick, 30000);

  /* ================================================================ calendar */
  const occById = new Map(D.occs.map(o => [o.id, o]));
  const fetched = [[parse(D.today).getTime() - 90 * 864e5, parse(D.today).getTime() + 62 * 864e5]];  // ranges already loaded
  const cal = { view: "month", cursor: parse(TODAY), sel: TODAY };
  const grid = $("#calGrid"), dayPane = $("#calDay"), title = $("#calTitle");
  const calF = () => Object.fromEntries($$("[data-cal-filters] [data-f]").map(s => [s.dataset.f, s.value]));
  function passes(o, f) {
    if (f.wound && (f.wound === "none" ? o.wound_id : String(o.wound_id) !== f.wound)) return false;
    if (f.kind && o.kind !== f.kind) return false;
    if (f.state) {
      if (f.state === "open") return !["done", "cancelled"].includes(o.state);
      if (f.state === "moved") return o.moved;
      if (f.state === "awaiting") return ["awaiting", "due"].includes(o.state);
      return o.state === f.state;
    }
    return true;
  }
  function byDay(start, end) {
    const f = calF(), m = {};
    occById.forEach(o => { if (o.on >= start && o.on <= end && passes(o, f)) (m[o.on] = m[o.on] || []).push(o); });
    Object.values(m).forEach(a => a.sort((x, y) => (x.time || "").localeCompare(y.time || "") || x.title.localeCompare(y.title)));
    return m;
  }
  function ensure(start, end) {
    const s0 = parse(start).getTime(), e0 = parse(end).getTime();
    if (fetched.some(([a, b]) => s0 >= a && e0 <= b)) return Promise.resolve();
    grid.setAttribute("aria-busy", "true");
    return fetch($("#occApi").innerHTML.trim() + `?start=${start}&end=${end}`, { credentials: "same-origin" }).then(r => r.json()).then(j => {
      (j.occs || []).forEach(o => occById.set(o.id, o));
      fetched.push([s0, e0]);
    }).catch(() => {}).finally(() => grid.removeAttribute("aria-busy"));
  }
  const chipHtml = (o, full) => `<button type="button" class="cr-cchip cat-${esc(o.family)} st-${esc(o.state)}${o.moved ? " moved" : ""}" data-occ-id="${esc(o.id)}" title="${esc(o.title)} · ${esc(o.label)}">
      <span class="cr-dot cat-${esc(o.family)}" aria-hidden="true"></span>${o.time ? `<b>${esc(o.time)}</b>` : ""}<span class="t">${esc(o.title)}</span>${full ? `<span class="cr-st st-${esc(o.state)}">${ico(STATE_ICON[o.state])}${esc(o.label)}</span>` : ""}${o.state === "done" ? `<span class="ok" aria-label="done">${ico("check")}</span>` : ""}</button>`;
  function renderCal() {
    if (!grid) return;
    const c = cal.cursor;
    let start, end;
    if (cal.view === "month") {
      const first = new Date(c.getFullYear(), c.getMonth(), 1);
      start = addDays(first, -((first.getDay() + 6) % 7));
      end = addDays(start, 41);
      title.textContent = c.toLocaleDateString("en-GB", { month: "long", year: "numeric" });
    } else if (cal.view === "week") {
      start = addDays(c, -((c.getDay() + 6) % 7)); end = addDays(start, 6);
      title.textContent = `${start.toLocaleDateString("en-GB", { day: "numeric", month: "short" })} – ${end.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}`;
    } else {
      start = end = new Date(c);
      title.textContent = c.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    }
    ensure(iso(start), iso(end)).then(() => draw(start, end));
  }
  function draw(start, end) {
    const m = byDay(iso(start), iso(end));
    grid.className = "cr-cal-grid v-" + cal.view;
    if (cal.view === "month") {
      const month = cal.cursor.getMonth();
      let h = '<div class="cr-cal-head" aria-hidden="true">' + ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d => `<span>${d}</span>`).join("") + "</div><div class=\"cr-cal-cells\" role=\"grid\">";
      for (let i = 0; i < 42; i++) {
        const d = addDays(start, i), k = iso(d), items = m[k] || [];
        const done = items.filter(o => o.state === "done").length;
        const cls = ["cr-cell", d.getMonth() !== month ? "out" : "", k === TODAY ? "today" : "", k === cal.sel ? "sel" : "", k < TODAY ? "past" : ""].join(" ");
        h += `<div class="${cls}" role="gridcell"><button type="button" class="cr-cell-btn" data-day="${k}" aria-label="${esc(d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }))}: ${items.length ? items.length + " activit" + (items.length === 1 ? "y" : "ies") + (done ? ", " + done + " done" : "") : "nothing scheduled"}"${k === cal.sel ? ' aria-current="date"' : ""}><span class="n">${d.getDate()}</span>${items.length ? `<span class="cnt">${done}/${items.length}</span>` : ""}</button>
          <div class="cr-cell-items">${items.slice(0, 3).map(o => chipHtml(o)).join("")}${items.length > 3 ? `<button type="button" class="cr-more-link" data-day="${k}">+${items.length - 3} more</button>` : ""}</div></div>`;
      }
      grid.innerHTML = h + "</div>";
    } else if (cal.view === "week") {
      let h = '<div class="cr-week">';
      for (let i = 0; i < 7; i++) {
        const d = addDays(start, i), k = iso(d), items = m[k] || [];
        h += `<section class="cr-wcol${k === TODAY ? " today" : ""}${k === cal.sel ? " sel" : ""}"><button type="button" class="cr-wcol-h" data-day="${k}"><small>${d.toLocaleDateString("en-GB", { weekday: "short" })}</small><b>${d.getDate()}</b></button>
          <div class="cr-wcol-items">${items.map(o => chipHtml(o)).join("") || '<p class="cr-none">—</p>'}</div>
          <button type="button" class="cr-add-day" data-new data-date="${k}" aria-label="Add a reminder on ${esc(d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }))}">${ico("plus")}</button></section>`;
      }
      grid.innerHTML = h + "</div>";
    } else {
      const k = iso(start), items = m[k] || [];
      grid.innerHTML = `<div class="cr-dayview">${items.length ? items.map(o => chipHtml(o, true)).join("") : `<div class="empty-state compact"><b>Nothing scheduled</b><p>No activities match on this day.</p></div>`}
        <button type="button" class="btn small" data-new data-date="${k}">${ico("plus")}Add a reminder on this day</button></div>`;
      cal.sel = k;
    }
    drawDay();
  }
  function drawDay() {
    if (!dayPane) return;
    const items = (byDay(cal.sel, cal.sel)[cal.sel] || []);
    const d = parse(cal.sel);
    dayPane.innerHTML = `<h3>${esc(d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }))}${cal.sel === TODAY ? ' <span class="cr-tag">Today</span>' : ""}</h3>
      ${items.length ? `<ul class="cr-day-list">${items.map(o => `<li>${chipHtml(o, true)}<small>${esc(o.kind_label)}${o.wound ? " · " + esc(o.wound) : ""}</small></li>`).join("")}</ul>` : '<p class="muted">Nothing scheduled on this day.</p>'}
      <button type="button" class="btn small primary" data-new data-date="${cal.sel}">${ico("plus")}Add reminder on this date</button>`;
  }
  if (grid) {
    root.addEventListener("click", e => {
      const chip = e.target.closest("[data-occ-id]");
      if (chip) { const o = occById.get(chip.dataset.occId); if (o) openOcc(o); return; }
      const day = e.target.closest("[data-day]");
      if (day && grid.contains(day)) {
        cal.sel = day.dataset.day;
        if (e.target.closest(".cr-more-link") || cal.view === "week") { cal.cursor = parse(cal.sel); cal.view = "day"; syncView(); renderCal(); }
        else { $$(".cr-cell.sel", grid).forEach(x => x.classList.remove("sel")); day.closest(".cr-cell").classList.add("sel"); drawDay(); }
        return;
      }
      const st = e.target.closest("[data-cal-step]");
      if (st) {
        const n = +st.dataset.calStep, c = cal.cursor;
        cal.cursor = cal.view === "month" ? new Date(c.getFullYear(), c.getMonth() + n, 1) : addDays(c, n * (cal.view === "week" ? 7 : 1));
        if (cal.view !== "month") cal.sel = iso(cal.cursor);
        renderCal(); return;
      }
      if (e.target.closest("[data-cal-today]")) { cal.cursor = parse(TODAY); cal.sel = TODAY; renderCal(); return; }
      const v = e.target.closest("[data-cal-view]");
      if (v) { cal.view = v.dataset.calView; if (cal.view !== "month") cal.cursor = parse(cal.sel); syncView(); renderCal(); }
    });
    $$("[data-cal-filters] select").forEach(s => s.addEventListener("change", renderCal));
    grid.addEventListener("keydown", e => {
      const b = e.target.closest(".cr-cell-btn");
      if (!b || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      const delta = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key];
      const k = iso(addDays(parse(b.dataset.day), delta));
      const t = $(`.cr-cell-btn[data-day="${k}"]`, grid);
      if (t) { t.focus(); t.click(); } else { cal.sel = k; cal.cursor = parse(k); renderCal(); setTimeout(() => { const x = $(`.cr-cell-btn[data-day="${k}"]`, grid); if (x) x.focus(); }, 60); }
    });
  }
  function syncView() { $$("[data-cal-view]").forEach(b => b.setAttribute("aria-pressed", b.dataset.calView === cal.view ? "true" : "false")); }

  /* ================================================================ manage filters */
  const manF = $$("[data-man-filters] [data-m]");
  function filterMan() {
    const f = Object.fromEntries(manF.map(s => [s.dataset.m, s.value.trim().toLowerCase()]));
    let shown = 0;
    $$(".cr-man-item").forEach(li => {
      const ok = (!f.q || li.dataset.q.includes(f.q)) && (!f.kind || li.dataset.kind === f.kind) && (!f.wound || li.dataset.wound === f.wound) && (!f.life || li.dataset.life === f.life);
      li.hidden = !ok; if (ok) shown++;
    });
    const empty = $("[data-man-empty]"); if (empty) empty.hidden = shown > 0;
  }
  manF.forEach(s => s.addEventListener(s.type === "search" ? "input" : "change", filterMan));

  /* ================================================================ care journey */
  const jHost = $("#journey");
  let jLimit = 30;
  function renderJourney() {
    if (!jHost) return;
    const f = Object.fromEntries($$("[data-j-filters] [data-j]").map(s => [s.dataset.j, s.value]));
    const items = D.journey.filter(j => (!f.from || j.on >= f.from) && (!f.to || j.on <= f.to) && (!f.kind || j.kind === f.kind)
      && (!f.wound || (f.wound === "none" ? !j.wound_id : String(j.wound_id) === f.wound))
      && (!f.state || (f.state === "moved" ? j.moved : f.state === "awaiting" ? ["awaiting"].includes(j.state) : j.state === f.state)));
    const groups = [];
    items.forEach(j => { const g = groups[groups.length - 1]; if (g && g.on === j.on) g.items.push(j); else groups.push({ on: j.on, items: [j] }); });
    const show = groups.slice(0, jLimit);
    jHost.innerHTML = show.length ? show.map(g => `<section class="cr-jr-day${g.on === TODAY ? " today" : ""}${g.on > TODAY ? " future" : ""}">
        <h3><span>${esc(fmt(g.on, { weekday: "long", day: "numeric", month: "long", year: "numeric" }))}</span>${g.on === TODAY ? '<span class="cr-tag">Today</span>' : g.on > TODAY ? '<span class="cr-tag">Scheduled</span>' : ""}</h3>
        <ol>${g.items.map(j => `<li class="cr-jr-item st-${esc(j.state)}">
          <span class="cr-jr-node cat-${esc(j.family)}" aria-hidden="true">${ico(j.event ? "history" : j.icon)}</span>
          <div class="cr-jr-body"><div class="cr-jr-top">${j.event ? `<b>${esc(j.title)}</b>` : `<button type="button" class="cr-link" data-occ-id="${esc(j.id)}">${esc(j.title)}</button>`}${j.time ? `<span class="cr-jr-time">${esc(j.time)}</span>` : ""}</div>
            <div class="cr-chips">${catChip(j)}${j.wound ? `<span class="cr-wound">${ico("map-pin")}${esc(j.wound)}</span>` : ""}${j.event ? `<span class="cr-st st-event">${ico("history")}${esc(j.label)}</span>` : pill(j)}</div>
            ${j.event && j.detail ? `<p class="cr-desc">${esc(j.detail)}</p>` : ""}
            ${j.history && j.history.length ? `<ul class="cr-jr-hist">${j.history.map(h => `<li><b>${esc(h.label)}</b> · ${esc(h.at)}${h.detail ? ` — ${esc(h.detail)}` : ""}</li>`).join("")}</ul>` : ""}
          </div></li>`).join("")}</ol></section>`).join("")
      : '<div class="empty-state compact"><b>Nothing to show</b><p>No activities match these filters.</p></div>';
    D.journey.forEach(j => { if (!j.event && !occById.has(j.id)) occById.set(j.id, j); });
    const more = $("[data-j-more]"); if (more) more.hidden = groups.length <= jLimit;
  }
  $$("[data-j-filters] [data-j]").forEach(s => s.addEventListener("change", () => { jLimit = 30; renderJourney(); }));
  const jm = $("[data-j-more]"); if (jm) jm.addEventListener("click", () => { jLimit += 30; renderJourney(); });

  /* ================================================================ tooltips for the charts */
  const tip = document.createElement("div");
  tip.className = "cr-tip"; tip.setAttribute("role", "tooltip"); tip.hidden = true; document.body.appendChild(tip);
  function showTip(el) { tip.textContent = el.dataset.tip; tip.hidden = false; const r = el.getBoundingClientRect(); const w = tip.offsetWidth;
    tip.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + "px"; tip.style.top = (r.top + window.scrollY - tip.offsetHeight - 8) + "px"; }
  $$("[data-tip]", root).forEach(el => {
    el.setAttribute("aria-label", el.dataset.tip);
    ["mouseenter", "focus"].forEach(ev => el.addEventListener(ev, () => showTip(el)));
    ["mouseleave", "blur"].forEach(ev => el.addEventListener(ev, () => { tip.hidden = true; }));
  });

  /* ================================================================ voice: read aloud */
  const SPEECH = { en: "en-IN", ta: "ta-IN", te: "te-IN", kn: "kn-IN" };
  const LANG = SPEECH[D.voice_lang] ? D.voice_lang : "en";
  const P = {  // short phrases around the patient's own text (titles are read as typed)
    en: { today: "today", tomorrow: "tomorrow", at: "at", none: "No care activities are scheduled for today.", sched: n => `You have ${n} care ${n === 1 ? "activity" : "activities"} today.`, done: "done", open: "not yet confirmed" },
    ta: { today: "இன்று", tomorrow: "நாளை", at: "நேரம்", none: "இன்று பராமரிப்பு செயல்கள் எதுவும் திட்டமிடப்படவில்லை.", sched: n => `இன்று ${n} பராமரிப்பு செயல்கள் உள்ளன.`, done: "முடிந்தது", open: "இன்னும் உறுதி செய்யப்படவில்லை" },
    te: { today: "ఈరోజు", tomorrow: "రేపు", at: "సమయం", none: "ఈరోజు సంరక్షణ కార్యకలాపాలు ఏవీ షెడ్యూల్ చేయలేదు.", sched: n => `ఈరోజు ${n} సంరక్షణ కార్యకలాపాలు ఉన్నాయి.`, done: "పూర్తయింది", open: "ఇంకా నిర్ధారించలేదు" },
    kn: { today: "ಇಂದು", tomorrow: "ನಾಳೆ", at: "ಸಮಯ", none: "ಇಂದು ಯಾವುದೇ ಆರೈಕೆ ಚಟುವಟಿಕೆಗಳು ನಿಗದಿಯಾಗಿಲ್ಲ.", sched: n => `ಇಂದು ${n} ಆರೈಕೆ ಚಟುವಟಿಕೆಗಳಿವೆ.`, done: "ಮುಗಿದಿದೆ", open: "ಇನ್ನೂ ದೃಢೀಕರಿಸಿಲ್ಲ" },
  }[LANG];
  const synth = window.speechSynthesis;
  const bar = $("#crVoice");
  let queue = [], paused = false;
  function pickVoice() {
    const vs = synth ? synth.getVoices() : [];
    const want = SPEECH[LANG].toLowerCase();
    return vs.find(v => v.lang.toLowerCase() === want) || vs.find(v => v.lang.toLowerCase().startsWith(LANG)) || null;
  }
  function dayWord(on) { return on === TODAY ? P.today : on === iso(addDays(parse(TODAY), 1)) ? P.tomorrow : parse(on).toLocaleDateString(SPEECH[LANG], { weekday: "long", day: "numeric", month: "long" }); }
  function occText(o) {
    if (LANG === "en") {
      const parts = [o.title + ".", `${o.kind_label}${o.wound ? ", for " + o.wound : ""}.`, `${o.on === TODAY ? "Today" : o.on === iso(addDays(parse(TODAY), 1)) ? "Tomorrow" : fmt(o.on, { weekday: "long", day: "numeric", month: "long" })}${o.time ? " at " + o.time : ", any time"}.`, `Status: ${o.label}.`];
      if (o.description) parts.push(o.description);
      return parts.join(" ");
    }
    return [o.title + ".", `${dayWord(o.on)}${o.time ? `, ${P.at} ${o.time}` : ""}.`, o.state === "done" ? P.done + "." : "", o.description || ""].filter(Boolean).join(" ");
  }
  function speak(texts, what) {
    if (!synth || typeof SpeechSynthesisUtterance === "undefined") { alert("Reading aloud isn't supported in this browser. Try Chrome, Edge or Safari."); return; }
    synth.cancel();
    const v = pickVoice();
    if (!v && LANG !== "en") { const t = $("[data-v-what]", bar); if (t) t.textContent = "No voice for your language is installed on this device; your browser's default voice is used."; }
    queue = texts.flatMap(t => t.split(/(?<=[.!?।])\s+/)).filter(Boolean);
    paused = false;
    bar.hidden = false;
    $("[data-v-state]", bar).textContent = "Reading aloud";
    if (v || LANG === "en") $("[data-v-what]", bar).textContent = what;
    $("[data-v-pause] span", bar).textContent = "Pause";
    const next = () => {
      if (!queue.length) { bar.hidden = true; return; }
      const u = new SpeechSynthesisUtterance(queue.shift());
      u.lang = SPEECH[LANG]; if (v) u.voice = v; u.rate = document.documentElement.classList.contains("comfort") ? 0.85 : 0.95;
      u.onend = next; u.onerror = () => { bar.hidden = true; };
      synth.speak(u);
    };
    next();
  }
  function speakOcc(o) { speak([occText(o)], o.title); }
  if (bar) {
    $("[data-v-pause]", bar).addEventListener("click", () => {
      if (!synth) return;
      if (paused) { synth.resume(); paused = false; $("[data-v-state]", bar).textContent = "Reading aloud"; $("[data-v-pause] span", bar).textContent = "Pause"; }
      else { synth.pause(); paused = true; $("[data-v-state]", bar).textContent = "Paused"; $("[data-v-pause] span", bar).textContent = "Resume"; }
    });
    $("[data-v-stop]", bar).addEventListener("click", () => { queue = []; if (synth) synth.cancel(); bar.hidden = true; });
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-speak-occ]");
    if (b && b.dataset.occ) { speakOcc(JSON.parse(b.dataset.occ)); return; }
    if (e.target.closest("[data-speak-today]")) {
      const items = D.occs.filter(o => o.on === TODAY && o.state !== "cancelled");
      speak(items.length ? [P.sched(items.length)].concat(items.map(occText)) : [P.none], "Today's care schedule");
    }
  });
  if (synth) synth.getVoices();
  // Reading aloud only ever starts from the buttons above; leaving or hiding the page stops it and empties the queue.
  const hush = () => { queue = []; if (synth) synth.cancel(); if (bar) bar.hidden = true; };
  window.addEventListener("pagehide", hush);
  document.addEventListener("visibilitychange", () => { if (document.hidden) hush(); });

  /* ================================================================ voice input (speech to text) */
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const micNote = form && $("[data-mic-note]", form);
  let rec = null, recBtn = null;
  $$("[data-mic]").forEach(b => {
    if (!SR) { b.hidden = true; return; }
    b.setAttribute("aria-pressed", "false");
    b.addEventListener("click", () => {
      if (rec) { rec.stop(); return; }
      const field = form.elements[b.dataset.mic];
      rec = new SR(); recBtn = b;
      rec.lang = SPEECH[LANG]; rec.interimResults = true; rec.continuous = false;
      const before = field.value;
      b.setAttribute("aria-pressed", "true"); b.classList.add("on");
      micNote.hidden = false; micNote.textContent = "Listening… speak now. Your browser's speech service turns speech into text; WoundScan AI does not record audio. Check the text before saving.";
      rec.onresult = ev => {
        const txt = Array.from(ev.results).map(r => r[0].transcript).join(" ").trim();
        field.value = (before ? before.trim() + " " : "") + txt;
        if (ev.results[ev.results.length - 1].isFinal) micNote.textContent = "Done. Please check the text above and correct it if needed before saving.";
      };
      rec.onerror = ev => {
        micNote.textContent = { "not-allowed": "Microphone permission was not given. You can type instead, or allow the microphone in your browser settings.",
          "no-speech": "I didn't hear anything. Press the microphone and try again.", network: "Voice input needs an internet connection. Please type instead.",
          "language-not-supported": "This browser can't recognise speech in your language. Please type instead." }[ev.error] || "Voice input stopped. You can type instead.";
      };
      rec.onend = () => { b.setAttribute("aria-pressed", "false"); b.classList.remove("on"); rec = null; recBtn = null; field.focus(); };
      try { rec.start(); } catch (_) { rec = null; }
    });
  });
  if (dlgRem) dlgRem.addEventListener("close", () => { if (rec) rec.abort(); if (micNote) micNote.hidden = true; });

  /* ================================================================ browser notifications button */
  const bn = $("[data-bn-toggle]"), bnMsg = $("[data-bn-msg]"), bnSt = $("[data-bn-status]");
  if (bn) bn.addEventListener("click", () => {
    const A = window.WoundScanAlerts;
    if (!A) return;
    bn.disabled = true;
    const done = () => { bn.disabled = false; };
    if (A.enabled()) {
      A.disable().then(() => { bn.textContent = "Turn on"; bnSt.textContent = "Off · only while WoundScan AI is open in a tab"; bnMsg.hidden = true; }).catch(() => {}).finally(done);
      return;
    }
    A.enable().then(p => {
      bn.textContent = "Turn off";
      bnSt.textContent = "On · only while WoundScan AI is open in a tab";
      bnMsg.hidden = false;
      bnMsg.textContent = p === "granted" ? "Browser notifications are on." + (A.test() ? " A test notification was shown." : "") : A.permText();
    }).catch(() => { bnMsg.hidden = false; bnMsg.textContent = "The setting couldn't be saved. Please try again."; }).finally(done);
  });

  /* ================================================================ start */
  showTab((location.hash || "#today").slice(1));
  window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));
  syncView();
  /* opened from a notification: /my/reminders?occ=<reminder id>:<date> shows that activity */
  const wantOcc = new URLSearchParams(location.search).get("occ");
  if (wantOcc && occById.has(wantOcc)) openOcc(occById.get(wantOcc));
})();
