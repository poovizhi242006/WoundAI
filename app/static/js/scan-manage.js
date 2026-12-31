/* Healing Timeline scan management: ⋮ menu (view / exclude / restore / delete), confirmations and
   in-place refresh of the summary cards, latest progress, graph, timeline and comparison.

   Every change is decided on the server (ownership, retention policy, recalculation); this file only asks
   for confirmation, sends one request at a time and swaps in the freshly rendered sections. */
(function () {
  "use strict";
  const $ = (sel, root) => (root || document).querySelector(sel);
  const csrf = () => { const m = $('meta[name="csrf-token"]'); return m ? m.content : ""; };
  const toast = (msg, kind) => { if (window.WSToast) window.WSToast(msg, kind); };
  const TEXT = {
    exclude: {
      title: "Exclude from healing tracking?",
      text: "Exclude this photo from healing tracking? Your original photo and its history will remain available, but this scan will no longer contribute to healing progress calculations.",
      note: "Nothing is deleted. You can restore it at any time from this menu.",
      go: "Exclude from tracking", busy: "Excluding…",
    },
    restore: {
      title: "Restore to healing tracking?",
      text: "Restore this photo to healing tracking? If it contains a valid measurement, it will be included in eligible progress calculations again.",
      note: "A photo without a confirmed measurement stays out of the graph. No measurement is created.",
      go: "Restore to tracking", busy: "Restoring…",
    },
  };
  let busy = false;

  /* ---------------------------------------------------------------- menu */
  function closeMenus(except) {
    document.querySelectorAll("[data-sm-menu].open").forEach(m => {
      if (m === except) return;
      m.classList.remove("open");
      if (m.parentElement) m.parentElement.classList.remove("sm-open");
      $(".sm-menu-list", m).hidden = true;
      $(".sm-menu-btn", m).setAttribute("aria-expanded", "false");
    });
  }
  function place(menu) {  // fixed position so the list is never clipped by the scrolling table
    const btn = $(".sm-menu-btn", menu), list = $(".sm-menu-list", menu);
    const r = btn.getBoundingClientRect(), w = list.offsetWidth, h = list.offsetHeight;
    const left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8));
    const below = r.bottom + 6 + h <= window.innerHeight - 8;
    // A transformed ancestor (e.g. the page-enter animation on <main>) becomes the reference box of a
    // fixed element, so subtract its offset to place the list against the viewport.
    let cb = list.parentElement, ox = 0, oy = 0;
    while (cb && cb !== document.documentElement) {
      const cs = getComputedStyle(cb);
      if (cs.transform !== "none" || cs.filter !== "none" || cs.perspective !== "none" || /paint|layout|strict|content/.test(cs.contain)) {
        const b = cb.getBoundingClientRect(); ox = b.left; oy = b.top; break;
      }
      cb = cb.parentElement;
    }
    list.style.left = (left - ox) + "px";
    list.style.top = ((below ? r.bottom + 6 : Math.max(8, r.top - 6 - h)) - oy) + "px";
  }
  function openMenu(menu) {
    closeMenus(menu);
    const list = $(".sm-menu-list", menu);
    list.hidden = false;
    menu.classList.add("open");
    menu.parentElement.classList.add("sm-open");  // lift the pinned cell above its neighbours
    $(".sm-menu-btn", menu).setAttribute("aria-expanded", "true");
    place(menu);
    const first = list.querySelector("[role=menuitem]");
    if (first) first.focus({ preventScroll: true });
  }
  document.addEventListener("click", e => {
    const btn = e.target.closest(".sm-menu-btn");
    if (btn) {
      e.stopPropagation();
      const menu = btn.closest("[data-sm-menu]");
      if (menu.classList.contains("open")) closeMenus(); else openMenu(menu);
      return;
    }
    if (!e.target.closest(".sm-menu-list")) closeMenus();
  });
  document.addEventListener("keydown", e => {
    const list = e.target.closest && e.target.closest(".sm-menu-list");
    if (e.key === "Escape" && document.querySelector("[data-sm-menu].open")) {
      const open = document.querySelector("[data-sm-menu].open");
      closeMenus(); $(".sm-menu-btn", open).focus(); return;
    }
    if (!list) return;
    const items = [...list.querySelectorAll("[role=menuitem]")], i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    if (e.key === "Home") { e.preventDefault(); items[0].focus(); }
    if (e.key === "End") { e.preventDefault(); items[items.length - 1].focus(); }
    if (e.key === "Tab") closeMenus();
  });
  window.addEventListener("resize", () => closeMenus());
  // Scrolling (page or table) keeps the open menu attached to its button; it closes once the button leaves view.
  document.addEventListener("scroll", () => {
    const open = document.querySelector("[data-sm-menu].open");
    if (!open) return;
    const r = $(".sm-menu-btn", open).getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) closeMenus(); else place(open);
  }, { passive: true, capture: true });

  /* ---------------------------------------------------------------- dialogs */
  const dlgView = $("#smView"), dlgConfirm = $("#smConfirm"), dlgDelete = $("#smDelete"), dlgBlocked = $("#smBlocked");
  if (!dlgView || typeof dlgView.showModal !== "function") return;
  let returnFocus = null;
  [dlgView, dlgConfirm, dlgDelete, dlgBlocked].forEach(d => {
    d.addEventListener("click", e => {
      if (e.target === d || e.target.closest("[data-sm-close]")) { if (!busy) d.close(); }
    });
    d.addEventListener("cancel", e => { if (busy) e.preventDefault(); });
    d.addEventListener("close", () => {
      if (returnFocus && document.contains(returnFocus)) returnFocus.focus();
    });
  });
  const showErr = (dlg, msg) => { const el = $("[data-sm-err]", dlg); el.textContent = msg || ""; el.hidden = !msg; };
  const menuBtnFor = id => $(`[data-scan-row="${id}"] .sm-menu-btn`);

  // A. View photo: a read-only copy of the stored details, nothing editable.
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-sm-view]");
    if (!t) return;
    closeMenus();
    const tpl = document.getElementById("sm-view-" + t.dataset.smView);
    if (!tpl) return;
    const body = $("[data-sm-view-body]", dlgView);
    body.replaceChildren(tpl.content.cloneNode(true));
    returnFocus = menuBtnFor(t.dataset.smView);
    dlgView.showModal();
    $(".sm-x", dlgView).focus();
  });

  // B/C. Exclude / restore.
  let pending = null;
  function askTracking(action, id, url) {
    const T = TEXT[action];
    pending = { action, id, url };
    $("[data-sm-title]", dlgConfirm).textContent = T.title;
    $("[data-sm-text]", dlgConfirm).textContent = T.text;
    const note = $("[data-sm-note]", dlgConfirm); note.textContent = T.note; note.hidden = false;
    const go = $("[data-sm-go]", dlgConfirm); go.textContent = T.go; go.disabled = false;
    showErr(dlgConfirm, "");
    returnFocus = menuBtnFor(id);
    dlgConfirm.showModal();
    go.focus();
  }
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-sm-action]");
    if (!t) return;
    closeMenus();
    askTracking(t.dataset.smAction, t.dataset.scan, t.dataset.url);
  });
  $("[data-sm-go]", dlgConfirm).addEventListener("click", async () => {
    if (busy || !pending) return;
    const { action, id, url } = pending, go = $("[data-sm-go]", dlgConfirm);
    busy = true; go.disabled = true; go.textContent = TEXT[action].busy;
    const row = $(`[data-scan-row="${id}"]`); if (row) row.classList.add("sm-busy");
    try {
      const body = new FormData(); body.append("action", action);
      const r = await fetch(url, { method: "POST", body, credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf(), "X-Requested-With": "fetch", Accept: "application/json" } });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) throw new Error(d.error || "That didn't work. Nothing was changed. Please try again.");
      await refresh(id);
      busy = false;
      dlgConfirm.close();
      toast(d.message, "success");
    } catch (err) {
      busy = false;
      if (row) row.classList.remove("sm-busy");
      showErr(dlgConfirm, err.message);
      go.disabled = false; go.textContent = TEXT[action].go;
    }
  });

  // D. Delete (separate from exclusion; restricted photos get an explanation and the exclusion option).
  let delPending = null;
  const ack = $("[data-sm-ack]", dlgDelete), delGo = $("[data-sm-go]", dlgDelete);
  ack.addEventListener("change", () => { delGo.disabled = !ack.checked || busy; });
  function showBlocked(reason, id) {
    delPending = delPending || { id };
    $("[data-sm-text]", dlgBlocked).textContent = reason;
    const row = $(`[data-scan-row="${id}"]`);
    const ex = row && row.querySelector('[data-sm-action="exclude"]');
    $("[data-sm-exclude-instead]", dlgBlocked).hidden = !ex;
    returnFocus = menuBtnFor(id);
    dlgBlocked.showModal();
  }
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-sm-delete]");
    if (!t) return;
    closeMenus();
    delPending = { id: t.dataset.scan, url: t.dataset.smDelete };
    if (t.dataset.blocked) { showBlocked(t.dataset.blocked, t.dataset.scan); return; }
    ack.checked = false; delGo.disabled = true; delGo.textContent = "Delete permanently";
    showErr(dlgDelete, "");
    const row = $(`[data-scan-row="${t.dataset.scan}"]`);
    $("[data-sm-exclude-instead]", dlgDelete).hidden = !(row && row.querySelector('[data-sm-action="exclude"]'));
    returnFocus = menuBtnFor(t.dataset.scan);
    dlgDelete.showModal();
    $("[data-sm-close]", dlgDelete).focus();  // the safe choice has focus
  });
  document.querySelectorAll("[data-sm-exclude-instead]").forEach(b => b.addEventListener("click", () => {
    if (busy || !delPending) return;
    const row = $(`[data-scan-row="${delPending.id}"]`);
    const ex = row && row.querySelector('[data-sm-action="exclude"]');
    b.closest("dialog").close();
    if (ex) askTracking("exclude", ex.dataset.scan, ex.dataset.url);
  }));
  delGo.addEventListener("click", async () => {
    if (busy || !delPending || !ack.checked) return;
    busy = true; delGo.disabled = true; delGo.textContent = "Deleting…";
    try {
      const body = new FormData(); body.append("csrf_token", csrf());
      const r = await fetch(delPending.url, { method: "POST", body, credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf(), "X-Requested-With": "fetch", Accept: "application/json" } });
      const d = await r.json().catch(() => ({}));
      if (r.status === 409 && d.restricted) {
        busy = false; dlgDelete.close(); showBlocked(d.error, delPending.id); return;
      }
      if (!r.ok || !d.ok) throw new Error(d.error || "We couldn't delete that photograph. Nothing was changed.");
      returnFocus = null;
      await refresh(null);
      busy = false;
      dlgDelete.close();
      toast("Photograph deleted. Your healing progress now uses the remaining photos.", "success");
    } catch (err) {
      busy = false;
      showErr(dlgDelete, err.message);
      delGo.disabled = !ack.checked; delGo.textContent = "Delete permanently";
    }
  });

  /* ---------------------------------------------------------------- refresh without reload */
  // Sections recalculated on the server. Order matters for inserting sections that were absent before.
  const SECTIONS = [".hp-hero", ".hp-cards", ".hp-date-warn", ".hp-latest", "#graph", "#compare"];
  async function refresh(focusId) {
    const r = await fetch(location.pathname + location.search, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
    if (!r.ok) { location.reload(); return; }
    const doc = new DOMParser().parseFromString(await r.text(), "text/html");
    if (!$("#graph", doc) || !$("#graph")) { location.reload(); return; }  // e.g. last photo deleted
    let anchor = null;
    SECTIONS.forEach(sel => {
      const cur = $(sel), next = $(sel, doc);
      if (cur && next) { cur.replaceWith(next); anchor = next; }
      else if (cur && !next) cur.remove();
      else if (!cur && next) {
        const after = anchor || $(".hp-cards-note") || $(".hp-cards");
        if (after) { after.after(next); anchor = next; }
      } else return;
    });
    // Re-initialise what lives inside the swapped sections.
    const W = window.WoundScan || {};
    if (W.progressChart) W.progressChart($("[data-hp-chart]"));
    if (W.compare) W.compare();
    document.querySelectorAll("[data-overlay-toggle]").forEach(t => t.addEventListener("change", () => {
      document.querySelectorAll(".hp-cmp .hp-ph").forEach(f => {
        const o = f.querySelector(".hp-ph-overlay"), base = f.querySelector("[data-photo]");
        if (!o) return;
        o.hidden = !t.checked; base.hidden = t.checked;
      });
    }));
    if (focusId) {
      const row = $(`[data-scan-row="${focusId}"]`);
      if (row) { row.classList.add("sm-flash"); returnFocus = $(".sm-menu-btn", row); }
    }
    document.dispatchEvent(new CustomEvent("sm:refreshed"));
  }
})();
