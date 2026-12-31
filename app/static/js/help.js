/* Help & Support: search across topics, guides and FAQs, FAQ filters and accordions, recently viewed (this device),
   step-by-step guide dialogs, "Ask WoundScan AI" (opens the existing assistant with the question filled in, never sent
   for the patient) and the support request form (saved on the server before any confirmation is shown). */
(function () {
  "use strict";
  const root = document.getElementById("hs");
  if (!root) return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const ico = n => { const el = $(`#hsIcons [data-i="${n}"]`); return el ? el.innerHTML : ""; };
  const toast = (m, k) => window.WSToast && window.WSToast(m, k);

  /* ================================================================ recently viewed (localStorage, this device) */
  const RKEY = "ws-help-recent";
  const recent = () => { try { return JSON.parse(localStorage.getItem(RKEY) || "[]"); } catch (_) { return []; } };
  function remember(id, title, type) {
    try { localStorage.setItem(RKEY, JSON.stringify([{ id, title, type }].concat(recent().filter(r => r.id !== id)).slice(0, 5))); } catch (_) { /* private mode */ }
    drawRecent();
  }
  function drawRecent() {
    const box = $("#hsRecent"), list = $("#hsRecentList"), items = recent().filter(r => document.getElementById(r.type === "guide" ? r.id : "faq-" + r.id));
    box.hidden = !items.length;
    list.innerHTML = items.map(r => `<li><button type="button" data-open-${r.type}="${esc(r.id)}">${esc(r.title)}</button></li>`).join("");
  }
  root.addEventListener("click", e => {
    if (e.target.closest("[data-clear-recent]")) { try { localStorage.removeItem(RKEY); } catch (_) { /* ignore */ } drawRecent(); }
  });

  /* ================================================================ FAQ accordions & filters */
  const faqs = $$(".hs-faq", root);
  const faqState = { filter: "popular", q: "" };
  function toggleFaq(item, open, record) {
    const btn = $("h3 button", item), panel = $(".hs-faq-a", item);
    open = open == null ? btn.getAttribute("aria-expanded") !== "true" : open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    panel.hidden = !open;
    item.classList.toggle("open", open);
    if (open && record !== false) remember(item.id.slice(4), $(".hs-faq-q", item).textContent, "faq");
  }
  function applyFaq() {
    let n = 0;
    const words = faqState.q.split(/\s+/).filter(Boolean);
    faqs.forEach(f => {
      const f1 = faqState.filter === "all" || (faqState.filter === "popular" ? f.dataset.popular === "1" : f.dataset.cat === faqState.filter);
      const ok = (faqState.q ? true : f1) && (!faqState.q || words.every(w => f.dataset.search.includes(w))) &&
                 (!faqState.q || faqState.filter === "popular" || faqState.filter === "all" || f.dataset.cat === faqState.filter);
      f.hidden = !ok; if (ok) n++;
    });
    $$("[data-faq-filter]", root).forEach(b => b.setAttribute("aria-pressed", b.dataset.faqFilter === faqState.filter ? "true" : "false"));
    $("#hsFaqEmpty").hidden = n > 0;
    $("#hsFaqCount").textContent = `${n} question${n === 1 ? "" : "s"}`;
  }
  root.addEventListener("click", e => {
    const q = e.target.closest(".hs-faq h3 button");
    if (q) { toggleFaq(q.closest(".hs-faq")); return; }
    const fb = e.target.closest("[data-faq-filter]");
    if (fb) { faqState.filter = fb.dataset.faqFilter; applyFaq(); return; }
    const show = e.target.closest("[data-faq-show]");
    if (show) {
      faqState.filter = show.dataset.faqShow; faqState.q = ""; $("#hsFaqQ").value = ""; applyFaq();
      $("#faq").scrollIntoView({ behavior: "smooth", block: "start" });
      const first = faqs.find(f => !f.hidden); if (first) setTimeout(() => $("h3 button", first).focus({ preventScroll: true }), 350);
      return;
    }
    const of = e.target.closest("[data-open-faq]");
    if (of) { openFaq(of.dataset.openFaq); return; }
    const og = e.target.closest("[data-open-guide]");
    if (og) { openGuide(og.dataset.openGuide); }
  });
  const faqQ = $("#hsFaqQ");
  faqQ.addEventListener("input", () => { faqState.q = faqQ.value.trim().toLowerCase(); applyFaq(); });
  function openFaq(id) {
    const item = document.getElementById("faq-" + id);
    if (!item) return;
    if (item.hidden) { faqState.filter = "all"; faqState.q = ""; faqQ.value = ""; applyFaq(); }
    toggleFaq(item, true);
    item.scrollIntoView({ behavior: "smooth", block: "center" });
    item.classList.remove("hs-hl"); void item.offsetWidth; item.classList.add("hs-hl");
    setTimeout(() => $("h3 button", item).focus({ preventScroll: true }), 300);
  }

  /* ================================================================ guides */
  function openGuide(id) {
    const d = document.getElementById(id);
    if (!d || typeof d.showModal !== "function") return;
    d.showModal();
    remember(id, $("h2", d).textContent, "guide");
  }
  let guideOpener = null;
  root.addEventListener("click", e => {
    const g = e.target.closest("[data-guide]");
    if (g) { guideOpener = g; openGuide(g.dataset.guide); }
  });
  $$(".hs-dialog").forEach(d => {
    d.addEventListener("click", e => { if (e.target.closest("[data-close]") || e.target === d) d.close(); });
    d.addEventListener("close", () => { if (guideOpener) guideOpener.focus(); });
  });

  /* ================================================================ global search */
  const qIn = $("#hsQ"), results = $("#hsResults"), resList = $("#hsResList"), resEmpty = $("#hsResEmpty"), resT = $("#hsResT");
  const index = [].concat(
    faqs.map(f => ({ type: "faq", id: f.id.slice(4), title: $(".hs-faq-q", f).textContent, sub: $(".hs-faq-cat", f).textContent, text: f.dataset.search })),
    $$(".hs-guide", root).map(g => ({ type: "guide", id: $("[data-guide]", g).dataset.guide, title: $("h3", g).textContent, sub: "Step-by-step guide", text: g.dataset.search })),
    $$(".hs-cat", root).map(c => ({ type: "topic", id: $("[data-faq-show]", c).dataset.faqShow, title: $("h3", c).textContent, sub: "Help topic",
                                   text: c.textContent.toLowerCase().replace(/\s+/g, " ") })));
  const hl = (t, words) => { let s = esc(t); words.forEach(w => { if (w.length > 1) s = s.replace(new RegExp(`(${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "ig"), "<mark>$1</mark>"); }); return s; };
  function runSearch() {
    const q = qIn.value.trim().toLowerCase();
    if (!q) { results.hidden = true; return; }
    const words = q.split(/\s+/).filter(Boolean);
    const scored = index.map(it => {
      const t = it.title.toLowerCase();
      let s = 0;
      for (const w of words) {
        if (t.includes(w)) s += 3; else if (it.text.includes(w)) s += 1; else if (w.length > 3 && it.text.includes(w.slice(0, -1))) s += .5; else return null;
      }
      return Object.assign({ s: s + (it.type === "guide" ? .5 : 0) }, it);
    }).filter(Boolean).sort((a, b) => b.s - a.s).slice(0, 10);
    results.hidden = false;
    resT.textContent = scored.length ? `${scored.length} result${scored.length === 1 ? "" : "s"} for “${qIn.value.trim()}”` : `No results for “${qIn.value.trim()}”`;
    resEmpty.hidden = scored.length > 0;
    resList.innerHTML = scored.map(r => `<li><button type="button" class="hs-res" data-res-type="${r.type}" data-res-id="${esc(r.id)}">
      <span class="hs-res-ic" aria-hidden="true">${ico(r.type)}</span><span><b>${hl(r.title, words)}</b><small>${esc(r.sub)}</small></span></button></li>`).join("");
  }
  let st;
  qIn.addEventListener("input", () => { clearTimeout(st); st = setTimeout(runSearch, 120); });
  qIn.addEventListener("keydown", e => {
    if (e.key === "Escape") { qIn.value = ""; runSearch(); }
    if (e.key === "Enter") { e.preventDefault(); const f = $(".hs-res", resList); if (f) f.click(); }
    if (e.key === "ArrowDown") { const f = $(".hs-res", resList); if (f) { e.preventDefault(); f.focus(); } }
  });
  resList.addEventListener("keydown", e => {
    const items = $$(".hs-res", resList), i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" && i < items.length - 1) { e.preventDefault(); items[i + 1].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); (i > 0 ? items[i - 1] : qIn).focus(); }
    if (e.key === "Escape") { qIn.focus(); }
  });
  resList.addEventListener("click", e => {
    const b = e.target.closest(".hs-res"); if (!b) return;
    const { resType: t, resId: id } = b.dataset;
    if (t === "faq") openFaq(id);
    else if (t === "guide") { guideOpener = b; openGuide(id); }
    else { const btn = $(`[data-faq-show="${id}"]`); if (btn) btn.click(); }
  });
  root.addEventListener("click", e => {
    const p = e.target.closest("[data-q]");
    if (p) { qIn.value = p.dataset.q; runSearch(); qIn.focus(); return; }
    if (e.target.closest("[data-clear-search]")) { qIn.value = ""; runSearch(); qIn.focus(); }
  });
  document.addEventListener("keydown", e => {
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) &&
        !document.activeElement.isContentEditable && !document.querySelector("dialog[open]") && !document.body.classList.contains("wsc-open")) {
      e.preventDefault(); qIn.focus();
    }
  });

  /* ================================================================ Ask WoundScan AI (existing assistant) */
  function ask(text) {
    const C = window.WoundScanChat;
    if (C && C.ask) C.ask(text || "");
    else if (C && C.open) C.open();
    else { const fab = document.getElementById("wscFab"); if (fab) fab.click(); }
  }
  root.addEventListener("click", e => {
    const a = e.target.closest("[data-ask]");
    if (a) { ask(a.dataset.ask); return; }
    if (e.target.closest("[data-ask-search]")) ask(qIn.value.trim() ? `How do I ${qIn.value.trim()} in WoundScan AI?` : "");
    if (e.target.closest("[data-ask-faq]")) ask(faqQ.value.trim());
  });

  /* ================================================================ support request form */
  const form = $("#hsForm"), ok = $("#hsSuccess"), send = $("#hsSend"), prog = $("#hsProgress"), formErr = $("#hsFormErr");
  const file = $("#hsFile"), drop = $(".hs-drop", form), fileName = $("[data-file-name]", form), fileClear = $("[data-file-clear]", form);
  const LIM = { subject: [5, 120], description: [20, 4000] };
  $$("[data-count-for]", form).forEach(c => {
    const el = document.getElementById(c.dataset.countFor);
    const upd = () => { c.textContent = `${el.value.length} / ${el.maxLength}`; };
    el.addEventListener("input", upd); upd();
  });
  function showErr(field, msg) {
    const p = $(`[data-err="${field}"]`, form);
    const input = form.elements[field];
    if (p) { p.textContent = msg || ""; p.hidden = !msg; }
    if (input && input.setAttribute) input.setAttribute("aria-invalid", msg ? "true" : "false");
  }
  function validate() {
    const errs = {};
    const cat = form.elements.category.value, sub = form.elements.subject.value.trim(), desc = form.elements.description.value.trim();
    if (!cat) errs.category = "Choose what the problem is about.";
    if (sub.length < LIM.subject[0]) errs.subject = `Write a subject of at least ${LIM.subject[0]} characters.`;
    if (desc.length < LIM.description[0]) errs.description = `Describe the problem in at least ${LIM.description[0]} characters, so it can be understood.`;
    const f = file.files[0];
    if (f) {
      if (!/\.(jpe?g|png|pdf)$/i.test(f.name)) errs.attachment = "Attach a JPG, PNG or PDF file.";
      else if (f.size > 5 * 1024 * 1024) errs.attachment = "The attachment is larger than 5 MB.";
    }
    ["category", "subject", "description", "attachment"].forEach(k => showErr(k, errs[k]));
    return errs;
  }
  ["category", "subject", "description"].forEach(k => form.elements[k].addEventListener("blur", () => {
    if (form.elements[k].getAttribute("aria-invalid") === "true") validate();
  }));
  file.addEventListener("change", () => {
    const f = file.files[0];
    drop.classList.toggle("has-file", !!f);
    fileName.textContent = f ? `${f.name} (${(f.size / 1024 / 1024).toFixed(1)} MB)` : "Add a screenshot or document";
    fileClear.hidden = !f;
    showErr("attachment", "");
    if (f) validate();
  });
  fileClear.addEventListener("click", () => { file.value = ""; file.dispatchEvent(new Event("change")); file.focus(); });

  form.addEventListener("submit", e => {
    e.preventDefault();
    formErr.hidden = true;
    const errs = validate();
    const first = Object.keys(errs)[0];
    if (first) { (form.elements[first] || file).focus(); toast("Please check the highlighted fields.", "error"); return; }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    xhr.setRequestHeader("Accept", "application/json");
    send.setAttribute("aria-busy", "true"); send.disabled = true; $("span", send).textContent = "Sending…";
    prog.hidden = false; $("span", prog).style.width = "8%";
    xhr.upload.onprogress = ev => { if (ev.lengthComputable) $("span", prog).style.width = `${Math.max(8, Math.round(ev.loaded / ev.total * 90))}%`; };
    xhr.onload = () => {
      let j = {};
      try { j = JSON.parse(xhr.responseText); } catch (_) { j = {}; }
      if (xhr.status >= 200 && xhr.status < 300 && j.ok) { $("span", prog).style.width = "100%"; done(j.ticket); return; }
      const errors = j.errors || { form: "Your request couldn't be sent. Please try again." };
      Object.entries(errors).forEach(([k, v]) => { if (k === "form") { formErr.textContent = v; formErr.hidden = false; } else showErr(k, v); });
      reset(); toast("Your request wasn't sent. Please check the form.", "error");
    };
    xhr.onerror = () => { formErr.textContent = "No connection. Your request wasn't sent; please try again."; formErr.hidden = false; reset(); };
    xhr.send(new FormData(form));
  });
  function reset() { send.removeAttribute("aria-busy"); send.disabled = false; $("span", send).textContent = "Submit request"; setTimeout(() => { prog.hidden = true; }, 300); }
  function done(t) {
    reset();
    form.hidden = true; ok.hidden = false;
    $("[data-ticket-id]", ok).textContent = t.ref;
    $("[data-ticket-link]", ok).href = t.url;
    ok.focus();
    // add it to My support requests
    const tr = document.createElement("tr");
    tr.innerHTML = `<td data-l="Ticket ID"><b class="hs-ref">${esc(t.ref)}</b></td><td data-l="Subject" class="hs-subj">${esc(t.subject)}</td>
      <td data-l="Category">${esc(t.category)}</td><td data-l="Submitted">${esc(t.created)}</td><td data-l="Status">${$("#hsStatusTpl").innerHTML}</td>
      <td data-l="Last updated">${esc(t.updated)}</td><td><a class="btn small" href="${esc(t.url)}" aria-label="Open request ${esc(t.ref)}">Open${$("#hsArrow").innerHTML}</a></td>`;
    $("#hsRows").prepend(tr);
    $("#hsTable").hidden = false; $("#hsReqEmpty").hidden = true;
    const n = $$("#hsRows tr").length;
    $$("[data-req-count]").forEach(el => { el.textContent = `${n} request${n === 1 ? "" : "s"}`; });
    toast(`Support request ${t.ref} saved.`);
  }
  $("[data-new-request]", ok).addEventListener("click", () => {
    form.reset(); file.dispatchEvent(new Event("change"));
    $$("[data-count-for]", form).forEach(c => { c.textContent = `0 / ${document.getElementById(c.dataset.countFor).maxLength}`; });
    ok.hidden = true; form.hidden = false; form.elements.category.focus();
  });

  /* ================================================================ start */
  drawRecent();
  applyFaq();
  const h = location.hash.slice(1);
  if (h.startsWith("faq-") && document.getElementById(h)) setTimeout(() => openFaq(h.slice(4)), 50);
  else if (h.startsWith("guide-") && document.getElementById(h)) setTimeout(() => openGuide(h), 50);
})();
