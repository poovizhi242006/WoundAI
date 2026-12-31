/* Notification centre: filters, search, date range, read/unread, delete, mark all read and clear read.
   Every change is a POST the server checks (only the signed-in patient's own notifications); without JavaScript the
   same forms work as normal page submissions. Counts shown here come back from the server after each change. */
(function () {
  "use strict";
  const root = document.getElementById("nc");
  if (!root) return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const live = $("#ncLive");
  const say = t => { if (live) { live.textContent = ""; setTimeout(() => { live.textContent = t; }, 30); } };
  const cards = () => $$(".nc-card", root);
  const state = { filter: "all", q: "", date: "", from: "", to: "" };

  /* ------------------------------------------------------------ filtering */
  function dayStart(offset) { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - offset); return d; }
  function inDate(ts) {
    if (!state.date) return true;
    const t = new Date(ts);
    if (state.date === "today") return t >= dayStart(0);
    if (state.date === "7" || state.date === "30") return t >= dayStart(Number(state.date) - 1);
    if (state.date === "custom") {
      if (state.from && t < new Date(state.from + "T00:00")) return false;
      if (state.to && t > new Date(state.to + "T23:59:59")) return false;
    }
    return true;
  }
  function matches(c) {
    const f = state.filter;
    if (f === "unread" && c.dataset.read !== "0") return false;
    if (f === "read" && c.dataset.read !== "1") return false;
    if (f === "important" && !["important", "action"].includes(c.dataset.pri)) return false;
    if (f.startsWith("cat:") && c.dataset.cat !== f.slice(4)) return false;
    if (state.q && !c.dataset.search.includes(state.q)) return false;
    return inDate(c.dataset.ts);
  }
  function apply(announce) {
    let shown = 0;
    cards().forEach(c => { const ok = matches(c); c.hidden = !ok; if (ok) shown++; });
    $$(".nc-day", root).forEach(h => { h.hidden = !cards().some(c => !c.hidden && c.dataset.group === h.dataset.day); });
    $$("[data-filter]", root).forEach(b => b.setAttribute("aria-pressed", b.dataset.filter === state.filter ? "true" : "false"));
    const any = cards().length > 0;
    const caught = $('[data-empty="caught"]', root), none = $('[data-empty="none"]', root);
    const onlyUnread = state.filter === "unread" && !state.q && !state.date;
    if (caught) caught.hidden = !(any && shown === 0 && onlyUnread);
    if (none) none.hidden = !(any && shown === 0 && !onlyUnread);
    if (!any && !$(".nc-empty.is-first", root)) location.reload();
    if (announce) say(shown === 1 ? "1 notification shown." : `${shown} notifications shown.`);
  }
  root.addEventListener("click", e => {
    const b = e.target.closest("[data-filter]");
    if (b) { state.filter = b.dataset.filter; apply(true); return; }
    if (e.target.closest("[data-reset]")) {
      Object.assign(state, { filter: "all", q: "", date: "", from: "", to: "" });
      const s = $("#ncSearch"), d = $("#ncDate");
      if (s) s.value = ""; if (d) d.value = ""; $("#ncRange") && ($("#ncRange").hidden = true);
      apply(true);
    }
  });
  const search = $("#ncSearch");
  let tmr;
  if (search) search.addEventListener("input", () => {
    clearTimeout(tmr);
    tmr = setTimeout(() => { state.q = search.value.trim().toLowerCase(); apply(true); }, 140);
  });
  const date = $("#ncDate");
  if (date) date.addEventListener("change", () => {
    state.date = date.value;
    $("#ncRange").hidden = date.value !== "custom";
    if (date.value === "custom") $("#ncFrom").focus();
    apply(true);
  });
  ["ncFrom", "ncTo"].forEach(id => { const el = document.getElementById(id); if (el) el.addEventListener("change", () => {
    state[id === "ncFrom" ? "from" : "to"] = el.value; apply(true); }); });

  /* ------------------------------------------------------------ server actions */
  function post(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin", body: body || new FormData(),
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", Accept: "application/json" } })
      .then(r => r.json().catch(() => ({})).then(j => (r.ok && j.ok !== false ? j : Promise.reject(j))));
  }
  function setCounts(c) {
    if (!c) return;
    $$("[data-count]", root).forEach(el => {
      const k = el.dataset.count === "all" ? "total" : el.dataset.count;
      if (k in c) el.textContent = c[k];
      else if (k.startsWith("cat:")) el.textContent = cards().filter(x => x.dataset.cat === k.slice(4)).length;
    });
    $$('[data-need="unread"]', root).forEach(b => { b.disabled = !c.unread; });
    $$('[data-need="read"]', root).forEach(b => { b.disabled = !c.read; });
    const bell = $(".nc-bell i", root);
    if (bell) { bell.textContent = c.unread > 99 ? "99+" : c.unread; bell.hidden = !c.unread; }
    document.querySelectorAll("[data-notif-badge]").forEach(b => {
      b.hidden = !c.unread; b.textContent = c.unread > 99 ? "99+" : c.unread; b.setAttribute("aria-label", `${c.unread} unread`);
    });
  }
  function markCard(card, read) {
    card.dataset.read = read ? "1" : "0";
    card.classList.toggle("is-unread", !read);
    const st = $("[data-state]", card); if (st) st.textContent = read ? "Read" : "Unread";
    const f = $("[data-nc-toggle]", card), btn = f && $("button", f), title = $(".nc-title", card).textContent.trim();
    if (f) {
      f.action = read ? f.dataset.unreadUrl : f.dataset.readUrl;
      btn.title = read ? "Mark as unread" : "Mark as read";
      btn.setAttribute("aria-label", `${btn.title}: ${title}`);
    }
  }
  function busy(el, on) { if (el) { el.setAttribute("aria-busy", on ? "true" : "false"); el.disabled = !!on; } }
  const toast = (m, k) => (window.WSToast ? window.WSToast(m, k) : say(m));
  function fail(j) { toast((j && j.error) || "That didn't work. Nothing was changed. Please check your connection and try again.", "error"); }

  root.addEventListener("submit", e => {
    const f = e.target;
    const card = f.closest(".nc-card");
    if (f.matches("[data-nc-toggle]")) {
      e.preventDefault();
      const btn = $("button", f), toRead = card.dataset.read === "0";
      busy(btn, true);
      post(f.action).then(j => { markCard(card, toRead); setCounts(j.counts); apply(false); say(j.message); btn.focus(); })
        .catch(fail).finally(() => busy(btn, false));
    } else if (f.matches("[data-nc-delete]")) {
      e.preventDefault();
      const btn = $("button", f);
      busy(btn, true);
      post(f.action).then(j => {
        const next = card.nextElementSibling && card.nextElementSibling.matches(".nc-card") ? card.nextElementSibling : null;
        card.classList.add("is-removing");
        setTimeout(() => {
          card.remove(); setCounts(j.counts); apply(false);
          const target = (next && $(".nc-ib", next)) || search;
          if (target) target.focus();
        }, 220);
        toast(j.message);
      }).catch(e2 => { busy(btn, false); fail(e2); });
    } else if (f.matches("[data-nc-readall]")) {
      e.preventDefault();
      const btn = $("button", f);
      busy(btn, true);
      post(f.action).then(j => { cards().forEach(c => markCard(c, true)); setCounts(j.counts); apply(false); toast(j.message); })
        .catch(fail).finally(() => { btn.removeAttribute("aria-busy"); btn.disabled = !(cards().some(c => c.dataset.read === "0")); });
    } else if (f.matches("[data-nc-clearform]")) {
      e.preventDefault();
      const btn = $("button.danger", f);
      busy(btn, true);
      post(f.action, new FormData(f)).then(j => {
        cards().filter(c => c.dataset.read === "1").forEach(c => c.remove());
        dlg.close(); setCounts(j.counts); apply(false); toast(j.message);
      }).catch(fail).finally(() => busy(btn, false));
    }
  });

  /* ------------------------------------------------------------ clear read: confirmation dialog */
  const dlg = $("#ncConfirm");
  const clearBtn = $("[data-nc-clear]", root);
  if (clearBtn && dlg) {
    clearBtn.addEventListener("click", () => {
      if (typeof dlg.showModal === "function") dlg.showModal();
      else if (confirm("Clear all read notifications? Unread notifications stay.")) $("[data-nc-clearform]", dlg).requestSubmit();
    });
    dlg.addEventListener("click", e => { if (e.target.closest("[data-close]") || e.target === dlg) dlg.close(); });
    dlg.addEventListener("close", () => clearBtn.focus());
  }

  /* ------------------------------------------------------------ browser notification status (from care-alerts.js) */
  const A = window.WoundScanAlerts;
  const bTxt = $("[data-nc-browser-txt]", root);
  if (A && bTxt && A.enabled()) {
    const p = A.permission();
    if (p === "denied") bTxt.textContent = "Blocked in this browser";
    else if (p === "unsupported") bTxt.textContent = "Not supported in this browser";
    else if (p === "default") bTxt.textContent = "On · browser permission needed";
  }

  /* ------------------------------------------------------------ new notifications while the page is open */
  document.addEventListener("ws:notifications", e => {
    const latest = Number(root.dataset.latest || 0);
    if (e.detail && e.detail.latest > latest) $("#ncNew").hidden = false;
  });

  apply(false);
})();
