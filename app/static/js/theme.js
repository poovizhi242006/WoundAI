/* WoundScan AI appearance runtime.
   - applies saved/changed preferences to <html> live (no reload)
   - follows the device light/dark setting while "System default" is selected
   - announces "ws:themechange" so charts drawn in JS can redraw with the theme's colours
   The first paint is handled by the inline bootstrap in templates/_theme_head.html. */
(function () {
  "use strict";
  const d = document.documentElement;
  const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const FLAGS = ["comfort", "hc", "reduce-motion", "focus-strong"];

  function fire() {
    document.dispatchEvent(new CustomEvent("ws:themechange", { detail: { theme: d.getAttribute("data-theme") } }));
  }

  function resolve(silent) {
    const pref = d.getAttribute("data-theme-pref") || "light";
    const dark = pref === "dark" || (pref === "system" && !!mq && mq.matches);
    const before = d.getAttribute("data-theme");
    d.setAttribute("data-theme", dark ? "dark" : "light");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#211B19" : "#FBA17E");
    if (!silent && before !== d.getAttribute("data-theme")) fire();
  }

  function remember() {
    try {
      localStorage.setItem("ws-ui", JSON.stringify({
        theme: d.getAttribute("data-theme-pref") || "light", text: d.getAttribute("data-text") || "md",
        density: d.getAttribute("data-density") || "standard", cls: FLAGS.filter(c => d.classList.contains(c)).join(" "),
      }));
    } catch (e) { /* private mode: the server copy still applies after sign-in */ }
  }

  /* ui: {theme, text_size, density, classes} as returned by POST /my/settings/prefs */
  function apply(ui) {
    if (!ui) return;
    d.classList.add("theme-switching");
    if (ui.theme) d.setAttribute("data-theme-pref", ui.theme);
    if (ui.text_size) d.setAttribute("data-text", ui.text_size);
    if (ui.density) d.setAttribute("data-density", ui.density);
    if (typeof ui.classes === "string") {
      const on = ui.classes.split(/\s+/);
      FLAGS.forEach(c => d.classList.toggle(c, on.includes(c)));
    }
    resolve(true);
    remember();
    fire();
    requestAnimationFrame(() => requestAnimationFrame(() => d.classList.remove("theme-switching")));
  }

  if (mq) {
    const onChange = () => { if ((d.getAttribute("data-theme-pref") || "light") === "system") resolve(false); };
    if (mq.addEventListener) mq.addEventListener("change", onChange); else if (mq.addListener) mq.addListener(onChange);
  }

  window.WoundScanTheme = {
    apply, resolve,
    current: () => d.getAttribute("data-theme"),
    /* a design token's current value, e.g. color("--line") */
    color: (name, fallback) => (getComputedStyle(d).getPropertyValue(name).trim() || fallback || ""),
  };
})();
