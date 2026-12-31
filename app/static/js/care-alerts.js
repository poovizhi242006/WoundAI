/* Care Reminder alerts outside the page: browser notifications (only while WoundScan AI is open in a tab and only after
   the patient switched them on and the browser granted permission) and the patient's timezone for reminder times.
   What is due is decided by the server (/my/care/reminders/api/alerts) with the same rules as the in-app banner:
   Settings > Notifications types, quiet hours, snoozes. Nothing is sent outside the browser. */
(function () {
  "use strict";
  const body = document.body;
  const url = body.dataset.careAlerts;
  if (!url) return;
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const supported = "Notification" in window;
  const SEEN = "ws-notified";
  let timer = null;

  function savePref(data) {
    return fetch("/my/settings/prefs", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(data) })
      .then(r => r.json().then(j => (r.ok ? j : Promise.reject(j))));
  }

  /* ------------------------------------------------------------ timezone */
  let deviceTz = "";
  try { deviceTz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (_) { deviceTz = ""; }
  if (deviceTz && !body.dataset.tz && !sessionStorage.getItem("ws-tz-sent")) {
    sessionStorage.setItem("ws-tz-sent", "1");
    savePref({ timezone: deviceTz }).then(() => { body.dataset.tz = deviceTz; }).catch(() => {});
  }
  document.querySelectorAll("[data-tz-diff]").forEach(el => {
    if (deviceTz && body.dataset.tz && deviceTz !== body.dataset.tz) {
      el.hidden = false;
      el.querySelectorAll("[data-tz-device]").forEach(b => { b.textContent = deviceTz; });
    }
  });
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-tz-use]");
    if (!b) return;
    savePref({ timezone: deviceTz }).then(() => { location.reload(); })
      .catch(() => alert("The timezone couldn't be saved. Please try again."));
  });

  /* ------------------------------------------------------------ permission */
  function permText() {
    if (!supported) return "This browser can't show notifications. Reminder alerts still appear inside WoundScan AI.";
    if (Notification.permission === "denied") return "Notifications are blocked for this site in your browser settings. Allow them there to use this; alerts inside WoundScan AI still work.";
    if (Notification.permission === "default") return "Your browser will ask for permission.";
    return "";
  }
  function showPerm() {
    document.querySelectorAll("[data-notify-perm]").forEach(el => {
      const on = body.dataset.browserAlerts === "1";
      const t = permText();
      el.textContent = t;
      el.hidden = !t || (!on && supported && Notification.permission === "default");
    });
  }
  function ask() {
    if (!supported) return Promise.resolve("unsupported");
    if (Notification.permission !== "default") return Promise.resolve(Notification.permission);
    return Notification.requestPermission();
  }
  /* Settings switch: settings.js saves the preference; this asks the browser for permission when it is turned on. */
  document.addEventListener("click", e => {
    const sw = e.target.closest('[data-pref="browser_alerts"]');
    if (!sw) return;
    const turningOn = sw.getAttribute("aria-checked") !== "true";
    body.dataset.browserAlerts = turningOn ? "1" : "0";
    if (turningOn) ask().then(() => { showPerm(); start(); }); else { stop(); showPerm(); }
  }, true);

  /* Public: used by the Care Reminders panel's own button. */
  window.WoundScanAlerts = {
    supported, permission: () => (supported ? Notification.permission : "unsupported"), permText,
    enable() {
      return ask().then(p => savePref({ browser_alerts: true }).then(() => { body.dataset.browserAlerts = "1"; start(); return p; }));
    },
    disable() { return savePref({ browser_alerts: false }).then(() => { body.dataset.browserAlerts = "0"; stop(); }); },
    enabled: () => body.dataset.browserAlerts === "1",
    test() {
      if (!supported || Notification.permission !== "granted") return false;
      new Notification("WoundScan AI · Care Reminders", { body: "Browser notifications are on. Reminder alerts will appear like this while WoundScan AI is open.", tag: "ws-test" });
      return true;
    },
  };

  /* ------------------------------------------------------------ polling */
  function seen() { try { return JSON.parse(localStorage.getItem(SEEN) || "[]"); } catch (_) { return []; } }
  function poll() {
    if (body.dataset.browserAlerts !== "1" || !supported || Notification.permission !== "granted") return;
    fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(r => (r.ok ? r.json() : null)).then(j => {
        if (!j || !j.enabled) return;
        const done = seen();
        const fresh = j.alerts.filter(a => !done.includes(a.id));
        fresh.slice(0, 3).forEach(a => {
          const n = new Notification("Care reminder: " + a.title, {
            body: [a.kind, a.when, a.wound, a.state].filter(Boolean).join(" · "), tag: a.id, requireInteraction: false });
          n.onclick = () => { window.focus(); location.href = "/my/reminders"; n.close(); };
        });
        if (fresh.length) localStorage.setItem(SEEN, JSON.stringify(done.concat(fresh.map(a => a.id)).slice(-300)));
      }).catch(() => {});
  }
  function start() { if (!timer) { poll(); timer = setInterval(poll, 60000); } }
  function stop() { clearInterval(timer); timer = null; }
  if (body.dataset.browserAlerts === "1") start();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { poll(); badge(); } });
  showPerm();

  /* ------------------------------------------------------------ notification centre badge
     The server also records due Care Reminders in Notifications when this is polled. Nothing leaves the browser. */
  const napi = body.dataset.notifApi;
  function badge() {
    if (!napi || document.hidden) return;
    fetch(napi, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(r => (r.ok ? r.json() : null)).then(j => {
        if (!j) return;
        document.querySelectorAll("[data-notif-badge]").forEach(b => {
          b.hidden = !j.unread; b.textContent = j.unread > 99 ? "99+" : j.unread; b.setAttribute("aria-label", `${j.unread} unread`);
        });
        document.dispatchEvent(new CustomEvent("ws:notifications", { detail: j }));
      }).catch(() => {});
  }
  if (napi) setInterval(badge, 60000);
})();
