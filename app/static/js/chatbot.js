/* WoundScan AI chat assistant: floating button, full-screen workspace, conversation history,
   multilingual replies, voice input (browser speech recognition) and spoken replies (browser speech synthesis).
   No audio is recorded or uploaded by WoundScan AI; the browser's own speech service turns speech into text. */
(function () {
  "use strict";
  const root = document.getElementById("wsChat");
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const API = root.dataset.api;
  const AI_ON = root.dataset.ai === "1";
  const panel = $("wscPanel"), fab = $("wscFab"), list = $("wscList"), msgs = $("wscMsgs"), scroll = $("wscScroll");
  const input = $("wscInput"), sendBtn = $("wscSend"), micBtn = $("wscMic"), note = $("wscNote"), empty = $("wscEmpty");
  const mobile = window.matchMedia("(max-width: 920px)");

  const SPEECH = { en: "en-IN", ta: "ta-IN", te: "te-IN", kn: "kn-IN", hi: "hi-IN" };
  const NAMES = { en: "English", ta: "Tamil", te: "Telugu", kn: "Kannada", hi: "Hindi" };
  const I18N = {
    en: {
      hello: "Hello! How can I help with your wound care today?",
      sub: "Ask me anything about your wound, in your own words. I'll explain your saved photos, measurements, reports and care records simply.",
      ph: "Ask about your wound, photos or reports…", listening: "Listening… speak now",
      q: ["Is my wound getting better?", "What does my latest photo show?", "What changed between my first and latest photos?",
        "What does my medical report say?", "Do I have any prescribed medicine?", "Why couldn't my latest photo be measured?",
        "What should I do if redness or swelling increases?", "What are my care reminders today?"],
    },
    ta: {
      hello: "வணக்கம்! இன்று உங்கள் காயப் பராமரிப்பில் நான் எப்படி உதவலாம்?",
      sub: "உங்கள் காயம் பற்றி உங்கள் சொந்த வார்த்தைகளில் எதையும் கேளுங்கள். உங்கள் சேமிக்கப்பட்ட புகைப்படங்கள், அளவுகள், அறிக்கைகள் மற்றும் பராமரிப்புப் பதிவுகளை எளிமையாக விளக்குகிறேன்.",
      ph: "உங்கள் காயம், புகைப்படங்கள் அல்லது அறிக்கைகள் பற்றிக் கேளுங்கள்…", listening: "கேட்கிறேன்… இப்போது பேசுங்கள்",
      q: ["என் காயம் குணமாகி வருகிறதா?", "என் சமீபத்திய புகைப்படம் என்ன காட்டுகிறது?",
        "என் முதல் மற்றும் சமீபத்திய புகைப்படங்களுக்கு இடையே என்ன மாறியுள்ளது?", "என் மருத்துவ அறிக்கை என்ன சொல்கிறது?",
        "எனக்கு ஏதேனும் மருந்து பரிந்துரைக்கப்பட்டுள்ளதா?", "என் சமீபத்திய புகைப்படத்தை ஏன் அளக்க முடியவில்லை?",
        "சிவப்பு அல்லது வீக்கம் அதிகரித்தால் நான் என்ன செய்ய வேண்டும்?", "இன்று என் பராமரிப்பு நினைவூட்டல்கள் என்ன?"],
    },
    te: {
      hello: "నమస్కారం! ఈరోజు మీ గాయం సంరక్షణలో నేను ఎలా సహాయపడగలను?",
      sub: "మీ గాయం గురించి మీ మాటల్లోనే ఏదైనా అడగండి. మీ సేవ్ చేసిన ఫోటోలు, కొలతలు, నివేదికలు మరియు సంరక్షణ రికార్డులను సులభంగా వివరిస్తాను.",
      ph: "మీ గాయం, ఫోటోలు లేదా నివేదికల గురించి అడగండి…", listening: "వింటున్నాను… ఇప్పుడు మాట్లాడండి",
      q: ["నా గాయం మానుతోందా?", "నా తాజా ఫోటో ఏమి చూపిస్తోంది?", "నా మొదటి మరియు తాజా ఫోటోల మధ్య ఏమి మారింది?",
        "నా వైద్య నివేదిక ఏమి చెబుతోంది?", "నాకు ఏదైనా మందు సూచించబడిందా?", "నా తాజా ఫోటోను ఎందుకు కొలవలేకపోయారు?",
        "ఎరుపు లేదా వాపు పెరిగితే నేను ఏమి చేయాలి?", "ఈరోజు నా సంరక్షణ రిమైండర్లు ఏమిటి?"],
    },
    kn: {
      hello: "ನಮಸ್ಕಾರ! ಇಂದು ನಿಮ್ಮ ಗಾಯದ ಆರೈಕೆಯಲ್ಲಿ ನಾನು ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?",
      sub: "ನಿಮ್ಮ ಗಾಯದ ಬಗ್ಗೆ ನಿಮ್ಮದೇ ಮಾತುಗಳಲ್ಲಿ ಏನನ್ನಾದರೂ ಕೇಳಿ. ನಿಮ್ಮ ಉಳಿಸಿದ ಫೋಟೋಗಳು, ಅಳತೆಗಳು, ವರದಿಗಳು ಮತ್ತು ಆರೈಕೆ ದಾಖಲೆಗಳನ್ನು ಸರಳವಾಗಿ ವಿವರಿಸುತ್ತೇನೆ.",
      ph: "ನಿಮ್ಮ ಗಾಯ, ಫೋಟೋಗಳು ಅಥವಾ ವರದಿಗಳ ಬಗ್ಗೆ ಕೇಳಿ…", listening: "ಕೇಳುತ್ತಿದ್ದೇನೆ… ಈಗ ಮಾತನಾಡಿ",
      q: ["ನನ್ನ ಗಾಯ ವಾಸಿಯಾಗುತ್ತಿದೆಯೇ?", "ನನ್ನ ಇತ್ತೀಚಿನ ಫೋಟೋ ಏನು ತೋರಿಸುತ್ತದೆ?", "ನನ್ನ ಮೊದಲ ಮತ್ತು ಇತ್ತೀಚಿನ ಫೋಟೋಗಳ ನಡುವೆ ಏನು ಬದಲಾಗಿದೆ?",
        "ನನ್ನ ವೈದ್ಯಕೀಯ ವರದಿ ಏನು ಹೇಳುತ್ತದೆ?", "ನನಗೆ ಯಾವುದಾದರೂ ಔಷಧ ಸೂಚಿಸಲಾಗಿದೆಯೇ?", "ನನ್ನ ಇತ್ತೀಚಿನ ಫೋಟೋವನ್ನು ಏಕೆ ಅಳೆಯಲಾಗಲಿಲ್ಲ?",
        "ಕೆಂಪು ಅಥವಾ ಊತ ಹೆಚ್ಚಾದರೆ ನಾನು ಏನು ಮಾಡಬೇಕು?", "ಇಂದು ನನ್ನ ಆರೈಕೆ ಜ್ಞಾಪನೆಗಳು ಯಾವುವು?"],
    },
    hi: {
      hello: "नमस्ते! आज आपके घाव की देखभाल में मैं कैसे मदद करूँ?",
      sub: "अपने घाव के बारे में अपने शब्दों में कुछ भी पूछिए। मैं आपकी सेव की गई तस्वीरें, माप, रिपोर्ट और देखभाल के रिकॉर्ड आसान भाषा में समझाऊँगा।",
      ph: "अपने घाव, तस्वीरों या रिपोर्ट के बारे में पूछिए…", listening: "सुन रहा हूँ… अब बोलिए",
      q: ["क्या मेरा घाव ठीक हो रहा है?", "मेरी ताज़ा तस्वीर क्या दिखाती है?", "मेरी पहली और ताज़ा तस्वीर में क्या बदला है?",
        "मेरी मेडिकल रिपोर्ट क्या कहती है?", "क्या मुझे कोई दवा लिखी गई है?", "मेरी ताज़ा तस्वीर का माप क्यों नहीं हो सका?",
        "अगर लाली या सूजन बढ़े तो मुझे क्या करना चाहिए?", "आज मेरे देखभाल रिमाइंडर क्या हैं?"],
    },
  };
  const P = {
    speaker: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
    pause: '<path d="M9 6v12M15 6v12"/>', play: '<path d="M8 5.5v13l10-6.5z"/>', stop: '<rect x="7" y="7" width="10" height="10" rx="2"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    more: '<circle cx="12" cy="5.5" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="12" cy="18.5" r="1.3"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>', archive: '<rect x="3.5" y="4" width="17" height="4.5" rx="1.2"/><path d="M5.5 8.5V18a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V8.5M10 12.5h4"/>',
    trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5a1.5 1.5 0 0 0 1.5 1.4h6a1.5 1.5 0 0 0 1.5-1.4l1-12.5"/>',
    retry: '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.6"/><path d="M4 4v4.6h4.6"/>', spark: '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9-1.9 5.1-1.9-5.1-5.1-1.9 5.1-1.9zM18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  };
  const ic = (n) => `<svg class="wsc-i" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${P[n]}</svg>`;
  const markTpl = document.querySelector("#wscTitle").closest(".wsc-brand").querySelector(".wsc-mark");

  const st = { lang: "auto", conv: null, archived: false, q: "", items: [], sending: false, oldest: null, lastLang: null, loaded: false };

  /* ---------------------------------------------------------------- API */
  function csrf() { const m = document.querySelector('meta[name="csrf-token"]'); return m ? m.content : ""; }
  async function api(path, method, body) {
    let r;
    try {
      r = await fetch(API + path, {
        method: method || "GET", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf(), Accept: "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (e) {
      const err = new Error("You appear to be offline or the server can't be reached. Check your connection and try again.");
      err.network = true; throw err;
    }
    let data = {};
    try { data = await r.json(); } catch (e) { /* HTML error page */ }
    if (r.redirected && /\/login/.test(r.url)) { const e = new Error("Your session has ended. Please sign in again."); e.status = 401; throw e; }
    if (!r.ok) { const e = new Error(data.error || `Request failed (${r.status}).`); e.status = r.status; e.data = data; throw e; }
    return data;
  }

  /* ---------------------------------------------------------------- layout */
  const LKEY = "wsc.layout.v1";
  const DEF = { mode: "page", sideW: 290, collapsed: false, w: 820, h: 680, big: false };
  let L = Object.assign({}, DEF);
  try { Object.assign(L, JSON.parse(localStorage.getItem(LKEY) || "{}")); } catch (e) { /* ignore */ }
  function saveLayout() { try { localStorage.setItem(LKEY, JSON.stringify(L)); } catch (e) { /* private mode */ } }
  function applyLayout() {
    ["window", "page", "full"].forEach((m) => panel.classList.toggle(m, L.mode === m));
    panel.classList.toggle("side-collapsed", !!L.collapsed && !mobile.matches);
    panel.classList.toggle("big", !!L.big);
    panel.style.setProperty("--wsc-side-w", `${L.sideW}px`);
    panel.style.setProperty("--wsc-w", `${L.w}px`);
    panel.style.setProperty("--wsc-h", `${L.h}px`);
    panel.querySelectorAll(".wsc-seg [data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === L.mode)));
    $("wscText").setAttribute("aria-pressed", String(!!L.big));
    $("wscResizer").setAttribute("aria-valuenow", String(L.sideW));
  }
  panel.querySelectorAll(".wsc-seg [data-mode]").forEach((b) => b.addEventListener("click", () => { L.mode = b.dataset.mode; saveLayout(); applyLayout(); }));
  $("wscText").addEventListener("click", () => { L.big = !L.big; saveLayout(); applyLayout(); });
  $("wscReset").addEventListener("click", () => { L = Object.assign({}, DEF, { big: L.big }); saveLayout(); applyLayout(); flash("Default layout restored.", "info"); });
  function toggleSide(show) {
    if (mobile.matches) { panel.classList.toggle("drawer", show); $("wscScrim").hidden = !show; if (show) $("wscNew").focus(); return; }
    L.collapsed = !show; saveLayout(); applyLayout();
  }
  $("wscSideClose").addEventListener("click", () => toggleSide(false));
  $("wscSideOpen").addEventListener("click", () => toggleSide(mobile.matches ? !panel.classList.contains("drawer") : true));
  $("wscScrim").addEventListener("click", () => toggleSide(false));
  mobile.addEventListener("change", () => { panel.classList.remove("drawer"); $("wscScrim").hidden = true; applyLayout(); });

  // drag the divider to resize the conversation list (keyboard: arrow keys)
  const resizer = $("wscResizer");
  const clampSide = (w) => Math.round(Math.max(220, Math.min(460, w, panel.clientWidth - 380)));
  resizer.addEventListener("pointerdown", (e) => {
    e.preventDefault(); resizer.setPointerCapture(e.pointerId); panel.classList.add("resizing");
    const left = panel.getBoundingClientRect().left;
    const move = (ev) => { L.sideW = clampSide(ev.clientX - left); applyLayout(); };
    const up = () => { panel.classList.remove("resizing"); resizer.removeEventListener("pointermove", move); resizer.removeEventListener("pointerup", up); saveLayout(); };
    resizer.addEventListener("pointermove", move); resizer.addEventListener("pointerup", up);
  });
  resizer.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); L.sideW = clampSide(L.sideW + (e.key === "ArrowRight" ? 16 : -16)); applyLayout(); saveLayout(); }
  });
  resizer.addEventListener("dblclick", () => { L.sideW = DEF.sideW; applyLayout(); saveLayout(); });
  // window mode: drag the top-left corner to resize (the window is anchored bottom-right)
  const grip = $("wscGrip");
  grip.addEventListener("pointerdown", (e) => {
    e.preventDefault(); grip.setPointerCapture(e.pointerId); panel.classList.add("gripping");
    const r = panel.getBoundingClientRect(), x0 = e.clientX, y0 = e.clientY;
    const move = (ev) => {
      L.w = Math.round(Math.max(440, Math.min(window.innerWidth - 48, r.width - (ev.clientX - x0))));
      L.h = Math.round(Math.max(420, Math.min(window.innerHeight - 48, r.height - (ev.clientY - y0))));
      applyLayout();
    };
    const up = () => { panel.classList.remove("gripping"); grip.removeEventListener("pointermove", move); grip.removeEventListener("pointerup", up); saveLayout(); };
    grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up);
  });

  /* ---------------------------------------------------------------- open / close */
  let lastFocus = null;
  function openPanel() {
    lastFocus = document.activeElement;
    panel.hidden = false; document.body.classList.add("wsc-open"); fab.setAttribute("aria-expanded", "true");
    $("wscFabDot").hidden = true;
    try { sessionStorage.setItem("wsc.open", "1"); } catch (e) { /* ignore */ }
    autosize();
    if (!st.loaded) boot(); else setTimeout(() => input.focus(), 60);
  }
  function hidePanel() {
    panel.hidden = true; document.body.classList.remove("wsc-open"); fab.setAttribute("aria-expanded", "false");
    closePop(); (lastFocus && document.contains(lastFocus) ? lastFocus : fab).focus();
  }
  function minimize() {
    stopSpeaking(); hidePanel();
    const dot = $("wscFabDot"); dot.hidden = !st.sending; dot.classList.toggle("busy", st.sending);
    try { sessionStorage.removeItem("wsc.open"); } catch (e) { /* ignore */ }
  }
  function closeAll() { stopSpeaking(); stopListening(); hidePanel(); try { sessionStorage.removeItem("wsc.open"); } catch (e) { /* ignore */ } }
  fab.addEventListener("click", openPanel);
  /* Choosing another section from the left menu (or the logo) moves the patient on: the assistant minimises, stops
     speaking and listening, and does not reopen on the next page. The conversation stays saved; the chat button reopens
     it where they left off. Capture phase, so it runs before the browser leaves the page. */
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("#side a[href], .side-brand[href]");
    if (!a || panel.hidden || panel.contains(a)) return;
    stopListening(); minimize();
  }, true);
  $("wscMin").addEventListener("click", minimize);
  $("wscClose").addEventListener("click", closeAll);
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (document.querySelector(".wsc-pop")) { closePop(); return; }
      if (recog) { stopListening(); return; }
      if (panel.classList.contains("drawer")) { toggleSide(false); return; }
      closeAll(); return;
    }
    if (e.key === "Tab") { // keep keyboard focus inside the dialog
      const f = [...panel.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
        .filter((el) => !el.disabled && el.offsetParent !== null);
      if (!f.length) return;
      if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
    }
  });

  async function boot() {
    st.loaded = true;
    applyLayout(); renderEmpty();
    if (!AI_ON) flash("The AI assistant is not set up on this server, so questions can't be answered right now. Your saved conversations are still shown.", "");
    try {
      const s = await api("/state");
      st.lang = s.language || "auto"; $("wscLang").value = st.lang; renderEmpty();
    } catch (e) { flash(e.message); }
    await loadList();
    let last = null;
    try { last = parseInt(sessionStorage.getItem("wsc.conv") || "", 10); } catch (e) { /* ignore */ }
    if (last && st.items.some((c) => c.id === last)) await openConv(last);
    setTimeout(() => input.focus(), 60);
  }

  /* ---------------------------------------------------------------- language */
  function uiLang() {
    if (st.lang !== "auto") return st.lang;
    return st.lastLang && I18N[st.lastLang] ? st.lastLang : "en";
  }
  function renderEmpty() {
    const t = I18N[uiLang()];
    $("wscHello").textContent = t.hello; $("wscHello").lang = uiLang();
    $("wscHelloSub").textContent = t.sub;
    input.placeholder = t.ph; input.lang = st.lang === "auto" ? "" : st.lang;
    const box = $("wscSuggest"); box.innerHTML = "";
    t.q.forEach((q) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "wsc-chip"; b.lang = uiLang();
      b.innerHTML = ic("spark") + "<span></span>"; b.lastChild.textContent = q;
      b.addEventListener("click", () => send(q));
      box.appendChild(b);
    });
  }
  $("wscLang").addEventListener("change", async (e) => {
    st.lang = e.target.value; renderEmpty();
    try { await api("/preferences", "PUT", { language: st.lang }); }
    catch (err) { flash(err.message); }
  });

  /* ---------------------------------------------------------------- notes */
  let noteTimer = null;
  function flash(text, kind, ms) {
    note.textContent = text; note.className = "wsc-note" + (kind ? " " + kind : ""); note.hidden = false;
    clearTimeout(noteTimer);
    if (ms !== 0) noteTimer = setTimeout(() => { note.hidden = true; }, ms || 9000);
  }

  /* ---------------------------------------------------------------- conversation list */
  function dayGroup(iso) {
    const d = new Date(iso), now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diff = (start - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5;
    if (diff <= 0) return "Today";
    if (diff === 1) return "Yesterday";
    if (diff < 7) return "Previous 7 days";
    if (diff < 30) return "Previous 30 days";
    return d.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  }
  function shortDate(iso) {
    const d = new Date(iso), now = new Date();
    return d.toDateString() === now.toDateString()
      ? d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" });
  }
  let searchTimer = null;
  $("wscSearch").addEventListener("input", (e) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { st.q = e.target.value.trim(); loadList(); }, 250); });
  [$("wscTabChats"), $("wscTabArch")].forEach((t) => t.addEventListener("click", () => {
    st.archived = t.dataset.archived === "1";
    $("wscTabChats").setAttribute("aria-selected", String(!st.archived)); $("wscTabArch").setAttribute("aria-selected", String(st.archived));
    loadList();
  }));
  async function loadList() {
    try {
      const d = await api(`/conversations?archived=${st.archived ? 1 : 0}&q=${encodeURIComponent(st.q)}`);
      st.items = d.conversations; renderList();
    } catch (e) { list.innerHTML = ""; const p = document.createElement("p"); p.className = "wsc-list-empty"; p.textContent = e.message; list.appendChild(p); }
  }
  function renderList() {
    list.innerHTML = "";
    if (!st.items.length) {
      const p = document.createElement("p"); p.className = "wsc-list-empty";
      p.textContent = st.q ? "No conversations match your search." : st.archived ? "No archived conversations." : "No conversations yet. Ask your first question to start one.";
      list.appendChild(p); return;
    }
    let group = null;
    st.items.forEach((c) => {
      const g = dayGroup(c.updated_at);
      if (g !== group) { group = g; const h = document.createElement("p"); h.className = "wsc-group"; h.textContent = g; list.appendChild(h); }
      const row = document.createElement("div");
      row.className = "wsc-item" + (c.id === st.conv ? " on" : ""); row.dataset.id = c.id;
      row.innerHTML = `<button type="button" class="wsc-item-open"><b></b><small></small></button>
        <button type="button" class="wsc-ib wsc-item-menu" aria-haspopup="menu" aria-expanded="false">${ic("more")}</button>`;
      const open = row.firstElementChild;
      open.querySelector("b").textContent = c.title; open.querySelector("small").textContent = shortDate(c.updated_at);
      if (c.id === st.conv) open.setAttribute("aria-current", "true");
      open.addEventListener("click", () => openConv(c.id));
      const mb = row.querySelector(".wsc-item-menu");
      mb.setAttribute("aria-label", `Options for ${c.title}`);
      mb.addEventListener("click", (e) => { e.stopPropagation(); menu(row, c, mb); });
      list.appendChild(row);
    });
  }
  function closePop() {
    document.querySelectorAll(".wsc-pop").forEach((p) => p.remove());
    document.querySelectorAll('.wsc-item-menu[aria-expanded="true"]').forEach((b) => b.setAttribute("aria-expanded", "false"));
  }
  document.addEventListener("click", (e) => { if (!e.target.closest(".wsc-pop")) closePop(); });
  function menu(row, c, btn) {
    const was = btn.getAttribute("aria-expanded") === "true";
    closePop(); if (was) return;
    btn.setAttribute("aria-expanded", "true");
    const pop = document.createElement("div");
    pop.className = "wsc-pop"; pop.setAttribute("role", "menu");
    const items = [["edit", "Rename", () => rename(row, c)],
      ["archive", c.archived ? "Move back to chats" : "Archive", () => archive(c)],
      ["trash", "Delete", () => remove(c), "danger"]];
    items.forEach(([icon, label, fn, cls]) => {
      const b = document.createElement("button"); b.type = "button"; b.setAttribute("role", "menuitem"); if (cls) b.className = cls;
      b.innerHTML = ic(icon) + "<span></span>"; b.lastChild.textContent = label;
      b.addEventListener("click", (e) => { e.stopPropagation(); closePop(); fn(); });
      pop.appendChild(b);
    });
    row.appendChild(pop); pop.querySelector("button").focus();
  }
  function rename(row, c) {
    const open = row.querySelector(".wsc-item-open");
    const field = document.createElement("input");
    field.className = "wsc-rename"; field.value = c.title; field.maxLength = 120; field.setAttribute("aria-label", "Conversation title");
    open.replaceWith(field); field.focus(); field.select();
    let done = false;
    const finish = async (save) => {
      if (done) return; done = true;
      const title = field.value.trim();
      if (save && title && title !== c.title) {
        try { const d = await api(`/conversations/${c.id}`, "PATCH", { title }); c.title = d.conversation.title; if (c.id === st.conv) $("wscSub").textContent = c.title; }
        catch (e) { flash(e.message); }
      }
      renderList();
    };
    field.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } if (e.key === "Escape") { e.stopPropagation(); finish(false); } });
    field.addEventListener("blur", () => finish(true));
  }
  async function archive(c) {
    try {
      await api(`/conversations/${c.id}`, "PATCH", { archived: !c.archived });
      flash(c.archived ? "Conversation moved back to your chats." : "Conversation archived. Find it under Archived.", "info", 4000);
      if (c.id === st.conv && !c.archived) newChat();
      loadList();
    } catch (e) { flash(e.message); }
  }
  async function remove(c) {
    const msg = "The conversation and all its messages will be permanently deleted. This can't be undone.";
    const yes = window.WSConfirm ? await window.WSConfirm({ title: `Delete “${c.title}”?`, message: msg, ok: "Delete chat" })
      : window.confirm(`Delete “${c.title}”?\n\n${msg}`);
    if (!yes) return;
    try {
      await api(`/conversations/${c.id}`, "DELETE");
      if (c.id === st.conv) newChat();
      flash("Conversation deleted.", "info", 4000); loadList();
    } catch (e) { flash(e.message); }
  }

  /* ---------------------------------------------------------------- conversations */
  function setConv(id, title) {
    st.conv = id;
    $("wscSub").textContent = title || "Answers from your own wound records";
    try { id ? sessionStorage.setItem("wsc.conv", String(id)) : sessionStorage.removeItem("wsc.conv"); } catch (e) { /* ignore */ }
    list.querySelectorAll(".wsc-item").forEach((r) => {
      const on = Number(r.dataset.id) === id; r.classList.toggle("on", on);
      const b = r.querySelector(".wsc-item-open"); if (b) on ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current");
    });
  }
  function newChat() {
    if (st.sending) return;
    stopSpeaking(); setConv(null); msgs.innerHTML = ""; $("wscMore").hidden = true; empty.hidden = false; st.oldest = null;
    if (mobile.matches) toggleSide(false);
    input.focus();
  }
  $("wscNew").addEventListener("click", newChat);
  async function openConv(id) {
    if (st.sending) { flash("Please wait for the current answer to finish.", "info", 3000); return; }
    stopSpeaking();
    try {
      const d = await api(`/conversations/${id}`);
      setConv(id, d.conversation.title);
      msgs.innerHTML = ""; empty.hidden = d.messages.length > 0;
      d.messages.forEach((m) => msgs.appendChild(msgEl(m)));
      st.oldest = d.messages.length ? d.messages[0].id : null;
      $("wscMore").hidden = !d.more;
      const lastA = [...d.messages].reverse().find((m) => m.role === "assistant");
      if (lastA) { st.lastLang = lastA.language; if (st.lang === "auto") renderEmpty(); }
      if (mobile.matches) toggleSide(false);
      toBottom(false);
    } catch (e) { flash(e.status === 404 ? "That conversation no longer exists." : e.message); if (e.status === 404) loadList(); }
  }
  $("wscMore").addEventListener("click", async () => {
    if (!st.conv || !st.oldest) return;
    const h = scroll.scrollHeight;
    try {
      const d = await api(`/conversations/${st.conv}?before=${st.oldest}`);
      const frag = document.createDocumentFragment(); d.messages.forEach((m) => frag.appendChild(msgEl(m)));
      msgs.prepend(frag); st.oldest = d.messages.length ? d.messages[0].id : st.oldest; $("wscMore").hidden = !d.more;
      scroll.scrollTop = scroll.scrollHeight - h;
    } catch (e) { flash(e.message); }
  });

  /* ---------------------------------------------------------------- messages */
  function esc(s) { return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  function inline(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*(?!\s)([^*]+?)\*(?!\*)/g, "$1<em>$2</em>"); }
  function md(text) { // small, safe subset: paragraphs, bullet / numbered lists, bold
    const out = []; let listTag = null, para = [];
    const flushPara = () => { if (para.length) { out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } };
    const closeList = () => { if (listTag) { out.push(`</${listTag}>`); listTag = null; } };
    text.replace(/\r/g, "").split("\n").forEach((raw) => {
      const line = raw.replace(/^#{1,6}\s+/, "").trimEnd();
      const ul = line.match(/^\s*[-*•]\s+(.*)$/), ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (ul || ol) {
        flushPara(); const tag = ul ? "ul" : "ol";
        if (listTag !== tag) { closeList(); out.push(`<${tag}>`); listTag = tag; }
        out.push(`<li>${inline((ul || ol)[1])}</li>`);
      } else if (!line.trim()) { flushPara(); closeList(); }
      else { closeList(); para.push(line.trim()); }
    });
    flushPara(); closeList();
    return out.join("");
  }
  function plain(text) { return text.replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{200D}]/gu, "").replace(/\*\*/g, "").replace(/^\s*[-*•]\s+/gm, "").replace(/^#{1,6}\s+/gm, ""); }
  function stamp(iso) {
    const d = iso ? new Date(iso) : new Date(), now = new Date();
    const t = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === now.toDateString() ? t : `${d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}, ${t}`;
  }
  function avatar(role) {
    const a = document.createElement("span"); a.className = "wsc-av"; a.setAttribute("aria-hidden", "true");
    if (role === "assistant") a.appendChild(markTpl.cloneNode(true));
    else { const n = document.querySelector(".side-user .avatar"); a.textContent = n ? n.textContent.trim() : "You"; }
    return a;
  }
  function msgEl(m) {
    const li = document.createElement("li");
    li.className = `wsc-msg ${m.role}` + (m.status === "failed" ? " failed" : "");
    li.dataset.id = m.id || ""; if (m.client_id) li.dataset.cid = m.client_id;
    li.appendChild(avatar(m.role));
    const body = document.createElement("div"); body.className = "wsc-body";
    const bubble = document.createElement("div"); bubble.className = "wsc-bubble";
    if (m.language) bubble.lang = m.language;
    if (m.role === "assistant") bubble.innerHTML = md(m.content); else bubble.textContent = m.content;
    const who = document.createElement("span"); who.className = "sr-only"; who.textContent = m.role === "assistant" ? "WoundScan AI said: " : "You said: ";
    bubble.prepend(who);
    body.appendChild(bubble);
    const meta = document.createElement("div"); meta.className = "wsc-meta";
    const time = document.createElement("time"); time.dateTime = m.created_at || new Date().toISOString(); time.textContent = stamp(m.created_at);
    meta.appendChild(time);
    if (m.role === "assistant") {
      const listen = actBtn("speaker", "Listen", `Read this answer aloud`);
      listen.setAttribute("aria-pressed", "false");
      listen.addEventListener("click", (ev) => speak(li, m.content, m.language || uiLang(), ev, m.id));
      const copy = actBtn("copy", "Copy", "Copy answer");
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(plain(m.content)); copy.innerHTML = ic("check") + "<span>Copied</span>"; setTimeout(() => { copy.innerHTML = ic("copy") + "<span>Copy</span>"; }, 1800); }
        catch (e) { flash("Copying isn't allowed in this browser."); }
      });
      listen.classList.add("wsc-listen");
      meta.append(listen, copy);
    }
    body.appendChild(meta);
    if (m.role === "user" && m.status === "failed") body.appendChild(errorRow(li, m));
    li.appendChild(body);
    return li;
  }
  function actBtn(icon, label, aria) {
    const b = document.createElement("button"); b.type = "button"; b.className = "wsc-act"; b.setAttribute("aria-label", aria);
    b.innerHTML = ic(icon) + "<span></span>"; b.lastChild.textContent = label; return b;
  }
  function errorRow(li, m) {
    const row = document.createElement("div"); row.className = "wsc-err"; row.setAttribute("role", "alert");
    const t = document.createElement("span"); t.textContent = m.error || "No answer was received."; row.appendChild(t);
    const last = !li.nextElementSibling;
    if (last) {
      const b = actBtn("retry", "Retry", "Try this question again");
      b.addEventListener("click", () => retry(li, m));
      row.appendChild(b);
    }
    return row;
  }
  function typing() {
    const li = document.createElement("li"); li.className = "wsc-msg assistant wsc-typing"; li.appendChild(avatar("assistant"));
    const body = document.createElement("div"); body.className = "wsc-body";
    body.innerHTML = '<div class="wsc-bubble"><span class="wsc-dots" aria-hidden="true"><i></i><i></i><i></i></span><span>Reading your records…</span></div>';
    li.appendChild(body);
    const txt = body.querySelector("span:last-child");
    const t1 = setTimeout(() => { txt.textContent = "Preparing your answer…"; }, 4000);
    const t2 = setTimeout(() => { txt.textContent = "Still working – the AI service is slow right now…"; }, 20000);
    li._stop = () => { clearTimeout(t1); clearTimeout(t2); li.remove(); };
    return li;
  }
  function toBottom(smooth) { requestAnimationFrame(() => scroll.scrollTo({ top: scroll.scrollHeight, behavior: smooth === false ? "auto" : "smooth" })); }

  /* ---------------------------------------------------------------- sending */
  function uid() { return (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : `c${Date.now()}${Math.random().toString(16).slice(2)}`; }
  function busy(on) {
    st.sending = on; sendBtn.disabled = on || !input.value.trim(); input.setAttribute("aria-busy", String(on));
    $("wscNew").disabled = on;
    const dot = $("wscFabDot"); if (!on && panel.hidden && dot.classList.contains("busy")) { dot.classList.remove("busy"); dot.hidden = false; }
  }
  async function send(text, cid) {
    text = (text || "").trim();
    if (!text || st.sending) return;
    if (!AI_ON) { flash("The AI assistant is not set up on this server, so questions can't be answered right now."); return; }
    stopListening(); stopSpeaking();
    cid = cid || uid();
    empty.hidden = true;
    const mine = msgEl({ role: "user", content: text, status: "pending", client_id: cid, language: null });
    msgs.querySelectorAll(`[data-cid="${cid}"]`).forEach((n) => n.remove());
    msgs.appendChild(mine);
    input.value = ""; autosize(); busy(true);
    const wait = typing(); msgs.appendChild(wait); toBottom();
    try {
      const d = await api("/messages", "POST", { conversation_id: st.conv, content: text, client_id: cid, language: st.lang });
      wait._stop();
      mine.replaceWith(msgEl(d.user_message));
      msgs.appendChild(msgEl(d.assistant_message));
      st.lastLang = d.assistant_message.language;
      const isNew = st.conv !== d.conversation.id;
      setConv(d.conversation.id, d.conversation.title);
      if (isNew || st.archived) { if (st.archived) { st.archived = false; $("wscTabChats").click(); } else loadList(); } else bumpList(d.conversation);
    } catch (e) {
      wait._stop();
      if (e.data && e.data.user_message) {          // saved, but the AI did not answer: offer a retry
        const um = e.data.user_message; mine.replaceWith(msgEl(um));
        if (e.data.conversation && st.conv !== e.data.conversation.id) { setConv(e.data.conversation.id, e.data.conversation.title); loadList(); }
      } else if (e.status === 409 || e.network || !e.status || e.status >= 500) {  // unknown outcome: retry safely with the same id
        mine.classList.add("failed");
        const row = document.createElement("div"); row.className = "wsc-err"; row.setAttribute("role", "alert");
        row.innerHTML = "<span></span>"; row.firstChild.textContent = e.message;
        const b = actBtn("retry", "Retry", "Send this question again"); b.addEventListener("click", () => send(text, cid));
        row.appendChild(b); mine.querySelector(".wsc-body").appendChild(row);
      } else {
        mine.remove(); input.value = text; autosize(); flash(e.message);
        if (!msgs.children.length) empty.hidden = false;
      }
    } finally { busy(false); toBottom(); }
  }
  function bumpList(c) {
    const item = st.items.find((x) => x.id === c.id);
    if (item) { Object.assign(item, c); st.items.sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1)); renderList(); }
    else loadList();
  }
  async function retry(li, m) {
    if (st.sending || !st.conv) return;
    busy(true);
    li.classList.remove("failed"); li.querySelectorAll(".wsc-err").forEach((n) => n.remove());
    const wait = typing(); msgs.appendChild(wait); toBottom();
    try {
      const d = await api(`/conversations/${st.conv}/retry`, "POST", { language: st.lang });
      wait._stop(); li.replaceWith(msgEl(d.user_message)); msgs.appendChild(msgEl(d.assistant_message));
      st.lastLang = d.assistant_message.language; bumpList(d.conversation);
    } catch (e) {
      wait._stop();
      const um = (e.data && e.data.user_message) || Object.assign({}, m, { status: "failed", error: e.message });
      li.replaceWith(msgEl(um));
    } finally { busy(false); toBottom(); }
  }
  function autosize() {
    sendBtn.disabled = st.sending || !input.value.trim();
    if (panel.hidden) return;                       // nothing to measure while closed
    input.style.height = "auto";
    const h = Math.max(46, Math.min(input.scrollHeight, 200));
    input.style.height = h + "px"; input.classList.toggle("scroll", input.scrollHeight > 200);
  }
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); send(input.value); }
  });
  $("wscForm").addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });

  /* ---------------------------------------------------------------- text to speech
     Speech starts ONLY from a real click on an answer's Listen button: nothing here runs on load, on a new answer,
     on opening a conversation or on navigation. One sentence is handed to the browser at a time, so Stop (and
     leaving the page, minimising or closing the chat, hiding the tab) silences it at once and nothing is left
     queued to play later. If a voice fails or stalls, the sentence is tried once more, then with the next voice
     for the language; only when every voice fails is a friendly message shown. */
  const synth = window.speechSynthesis;
  let voices = [], speaking = null;
  function loadVoices() { voices = synth ? synth.getVoices() : []; }
  if (synth) {
    synth.cancel();                               // clear anything a previous page left in the browser's queue
    loadVoices();
    synth.addEventListener ? synth.addEventListener("voiceschanged", loadVoices) : (synth.onvoiceschanged = loadVoices);
  }
  function voicesFor(lang) {
    const want = (SPEECH[lang] || "en-IN").toLowerCase(), base = want.slice(0, 2);
    const norm = (v) => (v.lang || "").replace("_", "-").toLowerCase();
    // Voices installed on the device first: they start at once and work offline. Online voices (Edge "Natural",
    // Google) sound better but can hang silently when the network or the speech service is slow, so they come after.
    const score = (v) => (norm(v) === want ? 4 : 0) + (v.localService ? 3 : 0) + (/natural|neural|google/i.test(v.name) ? 1 : 0);
    const all = voices.filter((v) => norm(v).startsWith(base)).sort((a, b) => score(b) - score(a));
    return all.slice(0, 4);
  }
  function waitForVoices(ms) {                    // some browsers fill the voice list a moment after load
    if (voices.length || !synth) return Promise.resolve();
    return new Promise((res) => {
      const done = () => { loadVoices(); res(); };
      const t = setTimeout(done, ms);
      synth.addEventListener && synth.addEventListener("voiceschanged", () => { clearTimeout(t); done(); }, { once: true });
    });
  }
  function speakable(text, lang) {
    let t = plain(text).replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/https?:\/\/\S+/g, "").replace(/[`_~#>|]/g, " ");
    t = lang === "en" ? t.replace(/cm²/g, " square centimetres").replace(/\s&\s/g, " and ").replace(/&/g, " and ")
                      : t.replace(/²/g, "2").replace(/&/g, " ");
    return t.replace(/[<>]/g, " ").replace(/[–—]/g, ", ");
  }
  function chunks(text, lang) {
    const MAX = 180, out = [];
    speakable(text, lang).split(/\n+/).forEach((line) => {
      (line.match(/[^.!?।]+[.!?।]*\s*/g) || []).forEach((s) => {
        s = s.replace(/\s+/g, " ").trim();
        while (s.length > MAX) {                  // long sentences stall online voices: cut at a comma or space
          let cut = Math.max(s.lastIndexOf(", ", MAX), s.lastIndexOf("; ", MAX));
          if (cut < 60) cut = s.lastIndexOf(" ", MAX);
          if (cut < 1) cut = MAX;
          out.push(s.slice(0, cut + 1).trim()); s = s.slice(cut + 1).trim();
        }
        if (/[\p{L}\p{N}]/u.test(s)) out.push(s);
      });
    });
    return out;
  }
  function setSpeakUI(li, state) {
    const b = li && li.querySelector(".wsc-listen");
    if (!b) return;
    const [icon, label, aria] = state === "idle" ? ["speaker", "Listen", "Read this answer aloud"]
      : state === "starting" ? ["speaker", "Starting…", "Starting to read this answer aloud. Press to stop."]
      : ["stop", "Stop speaking", "Stop reading this answer aloud"];
    b.innerHTML = ic(icon) + "<span></span>"; b.lastChild.textContent = label; b.setAttribute("aria-label", aria);
    b.setAttribute("aria-pressed", String(state !== "idle")); b.classList.toggle("on", state !== "idle");
  }
  function speak(li, text, lang, ev, mid) {
    if (!ev || !ev.isTrusted) return;            // only a real click by the user can start speech
    if (speaking && speaking.li === li) { stopSpeaking(); return; }   // same button again = Stop speaking
    stopSpeaking();
    if (!chunks(text, lang).length) return;
    // Saved answers are read by the server's voices (reliable); the browser's own voices are only the backup.
    if (mid && typeof Audio !== "undefined") speakServer(li, mid, lang, () => speakBrowser(li, text, lang));
    else speakBrowser(li, text, lang);
  }
  function speakServer(li, mid, lang, fallback) {
    const a = new Audio(`${API}/messages/${mid}/speech?lang=${encodeURIComponent(lang)}`);
    a.preload = "auto";
    const sp = { li, lang, audio: a, timers: [], server: true };
    speaking = sp; setSpeakUI(li, "starting");
    const live = () => speaking === sp;
    const giveUp = () => {
      if (!live()) return;
      clearTimers(sp); a.pause(); a.removeAttribute("src"); speaking = null;
      fallback();
    };
    a.addEventListener("playing", () => { if (live()) { clearTimers(sp); setSpeakUI(li, "playing"); } });
    a.addEventListener("ended", () => { if (live()) { speaking = null; setSpeakUI(li, "idle"); } });
    a.addEventListener("error", giveUp);
    sp.timers.push(setTimeout(giveUp, 30000));   // the server makes the audio in a few seconds; never wait forever
    const p = a.play();                           // started inside the click, so the browser allows the sound
    if (p && p.catch) p.catch((e) => {
      if (!live()) return;
      if (e && e.name === "NotAllowedError") { clearTimers(sp); speaking = null; setSpeakUI(li, "idle"); flash("The browser blocked reading aloud. Please press Listen again."); return; }
      giveUp();
    });
  }
  async function speakBrowser(li, text, lang) {
    if (!synth || typeof SpeechSynthesisUtterance === "undefined") { flash("Reading answers aloud isn't supported in this browser. Try Chrome, Edge or Safari."); return; }
    const parts = chunks(text, lang);
    if (!parts.length) return;
    const sp = { li, lang, parts, idx: 0, cands: [], ci: 0, retried: false, cur: null, timers: [], started: false, triedDefault: false };
    speaking = sp; setSpeakUI(li, "starting");
    await waitForVoices(1500);
    if (speaking !== sp) return;                  // stopped while waiting
    sp.cands = voicesFor(lang);
    if (!sp.cands.length) {
      speaking = null; setSpeakUI(li, "idle");
      flash(`No ${NAMES[lang] || "matching"} voice is available in this browser, so this answer can't be read aloud in ${NAMES[lang] || "this language"}. ` +
        "On Windows, add the voice in Settings › Time & language › Speech, or use Microsoft Edge, which includes online voices.", "", 14000);
      return;
    }
    if (synth.speaking || synth.pending) { synth.cancel(); await new Promise((r) => setTimeout(r, 120)); }   // a clean queue
    if (speaking !== sp) return;
    next(sp);
  }
  function clearTimers(sp) { sp.timers.forEach(clearTimeout); sp.timers = []; }
  function next(sp) {
    if (speaking !== sp) return;
    clearTimers(sp);
    if (sp.idx >= sp.parts.length) { speaking = null; setSpeakUI(sp.li, "idle"); return; }
    const text = sp.parts[sp.idx], voice = sp.cands[sp.ci], tok = {};
    sp.cur = tok;
    const live = () => speaking === sp && sp.cur === tok;
    let u;
    try {
      u = new SpeechSynthesisUtterance(text);
      if (voice) { u.voice = voice; u.lang = voice.lang; } else u.lang = SPEECH[sp.lang] || "en-IN";   // null: browser default
      u.rate = 0.92; u.pitch = 1;
    } catch (e) { setTimeout(() => live() && fail(sp, "error"), 0); return; }   // never leave the button on "Starting…"
    u.onstart = () => {
      if (!live()) return;
      sp.started = true; setSpeakUI(sp.li, "playing"); clearTimers(sp);
      sp.timers.push(setTimeout(() => live() && fail(sp, "stalled"), Math.max(15000, text.length * 160)));
    };
    u.onend = () => { if (!live()) return; sp.idx += 1; sp.retried = false; next(sp); };
    u.onerror = (e) => { if (live()) fail(sp, e.error || "error"); };
    sp.timers.push(setTimeout(() => live() && fail(sp, "no-start"), sp.started ? 8000 : 4000));   // a voice that never starts
    try { synth.speak(u); } catch (e) { setTimeout(() => live() && fail(sp, "error"), 0); return; }
    if (synth.paused) synth.resume();             // Chrome/Edge can leave the engine paused after an earlier cancel
  }
  function fail(sp, reason) {
    clearTimers(sp); sp.cur = null; synth.cancel();
    if (reason === "not-allowed") { speaking = null; setSpeakUI(sp.li, "idle"); flash("The browser blocked reading aloud. Please press Listen again."); return; }
    // A voice that never started is skipped at once (waiting longer rarely helps); an error mid-answer gets one retry.
    if (reason !== "no-start" && !sp.retried) sp.retried = true;   // same voice, same sentence, once more
    else { sp.ci += 1; sp.retried = false; }                       // then the next voice for this language
    if (sp.ci >= sp.cands.length && !sp.triedDefault) {            // last resort: the browser's own default voice
      sp.triedDefault = true; sp.cands.push(null);
    }
    if (sp.ci >= sp.cands.length) {
      speaking = null; setSpeakUI(sp.li, "idle");
      flash(`Sorry, this answer couldn't be read aloud just now: the ${NAMES[sp.lang] || ""} voice on this device didn't respond. ` +
        "Online voices need an internet connection. Please try Listen again in a moment.", "", 12000);
      return;
    }
    setTimeout(() => next(sp), 300);
  }
  function stopSpeaking() {
    const was = speaking; speaking = null;
    if (was) { clearTimers(was); was.cur = null; setSpeakUI(was.li, "idle"); }
    if (was && was.audio) { was.audio.pause(); was.audio.removeAttribute("src"); }
    if (synth) { synth.cancel(); if (synth.paused) synth.resume(); }
  }
  // Never keep talking after the user leaves: page change, refresh, closing the tab or switching away from it.
  window.addEventListener("pagehide", stopSpeaking);
  window.addEventListener("beforeunload", stopSpeaking);
  document.addEventListener("visibilitychange", () => { if (document.hidden) stopSpeaking(); });

  /* ---------------------------------------------------------------- speech to text */
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recog = null, base = "", toldPrivacy = false;
  function speechLang() {
    if (st.lang !== "auto") return st.lang;
    if (st.lastLang && SPEECH[st.lastLang]) return st.lastLang;
    const nav = (navigator.language || "en").slice(0, 2);
    return SPEECH[nav] ? nav : "en";
  }
  function stopListening() { if (recog) { try { recog.stop(); } catch (e) { /* ignore */ } } }
  function micUI(on, lang) {
    micBtn.setAttribute("aria-pressed", String(on)); micBtn.setAttribute("aria-label", on ? "Stop listening" : "Speak your question");
    micBtn.title = on ? "Stop listening" : "Speak your question";
    $("wscRec").hidden = !on;
    if (on) $("wscRecText").textContent = `${I18N[lang].listening} (${NAMES[lang]})`;
  }
  function listen() {
    if (recog) { stopListening(); return; }
    if (!SR) { flash("Voice input isn't available in this browser. Please use Google Chrome or Microsoft Edge on a computer or Android phone, or Safari on iPhone, or type your question.", "", 12000); return; }
    const lang = speechLang();
    const r = new SR();
    r.lang = SPEECH[lang]; r.interimResults = true; r.continuous = true; r.maxAlternatives = 1;
    base = input.value ? input.value.replace(/\s*$/, " ") : "";
    let finalText = "", gotAny = false, heardError = false;
    r.onstart = () => {
      micUI(true, lang);
      if (!toldPrivacy) { toldPrivacy = true; flash(`Listening in ${NAMES[lang]}. Your browser's speech service turns your voice into text; WoundScan AI does not record or store audio. To speak another language, change the language at the top first.`, "info", 9000); }
    };
    r.onresult = (ev) => {
      let interim = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const t = ev.results[i][0].transcript;
        if (ev.results[i].isFinal) finalText += t + " "; else interim += t;
      }
      if (!(finalText + interim).trim()) return;
      gotAny = true; input.value = (base + finalText + interim).replace(/\s+/g, " ").trimStart(); autosize();
    };
    r.onerror = (ev) => {
      const why = {
        "not-allowed": "Microphone access is blocked. Click the camera/microphone icon in the address bar, allow the microphone for this site, then try again.",
        "service-not-allowed": `Voice recognition for ${NAMES[lang]} isn't allowed or available in this browser. Please type your question.`,
        "no-speech": "I didn't hear anything. Press the microphone and speak close to it.",
        "audio-capture": "No microphone was found. Check that one is connected.",
        "network": "Voice recognition needs an internet connection (it uses your browser's speech service). Check your connection or type instead.",
        "language-not-supported": `This browser can't recognise ${NAMES[lang]} speech. Please type your question, or try Google Chrome.`,
        "aborted": null,
      }[ev.error];
      heardError = true;
      if (why !== null) flash(why || `Voice input stopped (${ev.error}).`, "", 10000);
    };
    r.onend = () => {
      recog = null; micUI(false, lang);
      input.value = input.value.trim(); autosize();
      if (gotAny) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); flash("Check the text, edit it if needed, then press Send.", "info", 5000); }
      else if (!heardError) flash(`No words were recognised in ${NAMES[lang]}. Press the microphone and speak clearly, close to it.`, "", 8000);
    };
    try { r.start(); recog = r; } catch (e) { flash("Voice input couldn't start. Please try again."); }
  }
  micBtn.addEventListener("click", listen);
  $("wscRecStop").addEventListener("click", stopListening);

  /* ---------------------------------------------------------------- start */
  applyLayout(); autosize();
  let reopen = false;
  try { reopen = sessionStorage.getItem("wsc.open") === "1"; } catch (e) { /* ignore */ }
  if (root.dataset.autoopen === "1" || reopen) openPanel();
  /* Help & Support "Ask WoundScan AI": open the assistant with a question filled in. It is not sent: the patient reads,
     edits and sends it themselves. */
  function ask(text) {
    openPanel();
    if (!text) return;
    const fill = () => {
      if (input.value.trim() && input.value !== text) return;
      input.value = text; autosize(); input.focus(); input.setSelectionRange(text.length, text.length);
    };
    fill(); setTimeout(fill, 450);
  }
  window.WoundScanChat = { open: openPanel, close: closeAll, ask };
  document.querySelectorAll("[data-open-chat]").forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); openPanel(); }));
})();
