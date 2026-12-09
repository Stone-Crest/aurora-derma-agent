/*! Aurora clinic chat widget. Add one line to any page:
    <script src="widget.js" defer data-api="https://YOUR-SERVER" data-name="Clinic name" data-color="#1a6b5a"
            data-phone="+91 90000 00000" data-whatsapp="919000000000" data-key=""></script>
   Everything the visitor or the bot types is shown as plain text (never as HTML). */
   (function () {
    "use strict";
    if (window.AuroraChat) { return; }
  
    var scriptEl = document.currentScript || document.querySelector("script[data-api]");
    var ds = (scriptEl && scriptEl.dataset) || {};
  
    function cleanColor(v) { return /^#[0-9a-fA-F]{3,8}$/.test(v || "") ? v : "#1a6b5a"; }
    var cfg = {
      apiUrl: (ds.api || "http://127.0.0.1:8000").replace(/\/+$/, ""),
      apiKey: ds.key || "",           // visible to anyone who views this file: it is not a real secret
      name: ds.name || "Clinic assistant",
      color: cleanColor(ds.color),
      phone: (ds.phone || "").replace(/[^\d+]/g, ""),
      phoneLabel: ds.phone || "",
      whatsapp: (ds.whatsapp || "").replace(/\D/g, ""),
      greeting: ds.greeting || "Hi! I can answer questions about the clinic and help you book, change or cancel an appointment. How can I help?",
      retryMs: parseInt(ds.retryMs, 10) || 5000
    };
  
    // ---------- text formatting (pure, no DOM) ----------
    function parseInline(s) {
      var out = [], re = /\*\*([^*]+)\*\*/g, last = 0, m;
      while ((m = re.exec(s))) {
        if (m.index > last) { out.push({ t: "text", v: s.slice(last, m.index) }); }
        out.push({ t: "strong", v: m[1] });
        last = re.lastIndex;
      }
      if (last < s.length) { out.push({ t: "text", v: s.slice(last) }); }
      return out;
    }
    function parseRich(text) {
      var blocks = [], list = null;
      String(text || "").split(/\r?\n/).forEach(function (line) {
        var m = /^\s*(?:[-*\u2022]|\d+[.)])\s+(.*)$/.exec(line);
        if (m) {
          if (!list) { list = { type: "list", items: [] }; blocks.push(list); }
          list.items.push(parseInline(m[1]));
        } else if (!line.trim()) {
          list = null;
        } else {
          list = null;
          blocks.push({ type: "p", inline: parseInline(line) });
        }
      });
      return blocks;
    }
  
    // ---------- storage (survives a page refresh, not a closed tab) ----------
    function store(k, v) { try { if (v === null) { sessionStorage.removeItem(k); } else { sessionStorage.setItem(k, v); } } catch (e) {} }
    function load(k) { try { return sessionStorage.getItem(k); } catch (e) { return null; } }
    var sid = load("aurora_sid");
    var messages = [];
    try { messages = JSON.parse(load("aurora_msgs") || "[]"); } catch (e) { messages = []; }
    if (!Array.isArray(messages)) { messages = []; }
  
    // ---------- DOM (inside a shadow root so the page's CSS cannot break it) ----------
    var host = document.createElement("div");
    host.id = "aurora-chat-root";
    host.style.setProperty("--accent", cfg.color);
    var root = host.attachShadow({ mode: "open" });
    root.innerHTML =
      '<style>' +
      ':host{all:initial}*{box-sizing:border-box;font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}' +
      '[hidden]{display:none!important}' +
      '.launcher{position:fixed;right:20px;bottom:20px;z-index:2147483000;display:flex;align-items:center;gap:8px;padding:12px 18px;border:0;border-radius:999px;background:var(--accent);color:#fff;font-size:15px;cursor:pointer;box-shadow:0 6px 20px rgba(0,0,0,.25)}' +
      '.launcher svg{width:22px;height:22px;fill:#fff}' +
      '.panel{position:fixed;right:20px;bottom:20px;z-index:2147483001;width:380px;height:600px;max-height:calc(100vh - 40px);display:flex;flex-direction:column;background:#fff;color:#1c1c1c;border-radius:16px;box-shadow:0 10px 40px rgba(0,0,0,.3);overflow:hidden}' +
      '.panel.expanded{width:440px;height:680px}' +
      'header{display:flex;align-items:center;gap:4px;padding:12px 14px;background:var(--accent);color:#fff}' +
      '.titles{flex:1;display:flex;flex-direction:column;min-width:0}' +
      '.title{font-size:16px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.sub{font-size:12px;opacity:.85}' +
      '.icon{width:32px;height:32px;border:0;border-radius:8px;background:rgba(255,255,255,.15);color:#fff;font-size:16px;cursor:pointer}' +
      '.icon:hover{background:rgba(255,255,255,.3)}' +
      '.notice{margin:0;padding:6px 14px;font-size:12px;background:#fff7e0;color:#5c4a00}' +
      '.messages{flex:1;overflow-y:auto;padding:12px;background:#f6f7f8}' +
      '.msg{max-width:86%;margin:6px 0;padding:9px 12px;border-radius:14px;font-size:14.5px;line-height:1.45;overflow-wrap:anywhere}' +
      '.msg p{margin:0 0 6px}.msg p:last-child{margin-bottom:0}.msg ul{margin:4px 0 0;padding-left:18px}' +
      '.msg.user{margin-left:auto;background:var(--accent);color:#fff;border-bottom-right-radius:4px;white-space:pre-wrap}' +
      '.msg.bot{background:#fff;border:1px solid #e1e3e6;border-bottom-left-radius:4px}' +
      '.msg.error{background:#fdecea;border-color:#f5c6c0;color:#7a1c12}' +
      '.typing{color:#666;display:flex;align-items:center;gap:8px}' +
      '.dots span{display:inline-block;width:6px;height:6px;margin-right:3px;border-radius:50%;background:#999;animation:blink 1.2s infinite both}' +
      '.dots span:nth-child(2){animation-delay:.2s}.dots span:nth-child(3){animation-delay:.4s}' +
      '@keyframes blink{0%,80%,100%{opacity:.25}40%{opacity:1}}' +
      '.chips{display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px 0;background:#f6f7f8}' +
      '.chip{padding:7px 12px;border:1px solid var(--accent);border-radius:999px;background:#fff;color:var(--accent);font-size:13.5px;cursor:pointer}' +
      '.status{margin:0;padding:4px 14px;font-size:12.5px;background:#e8f3ef;color:#12584a}' +
      '.composer{display:flex;gap:8px;padding:10px 12px calc(10px + env(safe-area-inset-bottom,0px));border-top:1px solid #e1e3e6;background:#fff}' +
      '.composer input{flex:1;min-width:0;padding:10px 12px;border:1px solid #b9bec4;border-radius:10px;font-size:16px}' +
      '.send{padding:0 16px;border:0;border-radius:10px;background:var(--accent);color:#fff;font-size:15px;cursor:pointer}' +
      '.send:disabled,.composer input:disabled{opacity:.55;cursor:not-allowed}' +
      '.links{display:flex;justify-content:center;gap:16px;padding:6px 12px calc(10px + env(safe-area-inset-bottom,0px));background:#fff;font-size:13px}' +
      '.links a{color:var(--accent);text-decoration:none;font-weight:600}' +
      'button:focus-visible,input:focus-visible,a:focus-visible{outline:3px solid #ffbf47;outline-offset:2px}' +
      '@media (max-width:520px){.panel,.panel.expanded{inset:0;width:100%;height:100%;max-height:none;border-radius:0}.launcher{right:14px;bottom:14px}[data-act="expand"]{display:none}}' +
      '@media (prefers-reduced-motion:reduce){.dots span{animation:none}}' +
      '</style>' +
      '<button class="launcher" type="button" aria-label="Open chat">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/></svg><span>Chat with us</span></button>' +
      '<section class="panel" role="dialog" aria-label="Chat with the clinic assistant" hidden>' +
      '<header><div class="titles"><strong class="title"></strong><span class="sub">AI assistant</span></div>' +
      '<button class="icon" type="button" data-act="reset" aria-label="Start a new chat" title="New chat">&#8635;</button>' +
      '<button class="icon" type="button" data-act="expand" aria-label="Make the chat bigger" title="Bigger">&#10530;</button>' +
      '<button class="icon" type="button" data-act="close" aria-label="Close chat" title="Close">&#10005;</button></header>' +
      '<p class="notice">AI assistant. It cannot diagnose or prescribe. In an emergency call 112.</p>' +
      '<div class="messages" role="log" aria-live="polite"></div>' +
      '<div class="chips"></div><p class="status" hidden></p>' +
      '<form class="composer"><input type="text" maxlength="1000" placeholder="Type your message" aria-label="Your message" autocomplete="off" enterkeyhint="send">' +
      '<button class="send" type="submit">Send</button></form>' +
      '<footer class="links" hidden></footer></section>';
  
    function $(sel) { return root.querySelector(sel); }
    var launcher = $(".launcher"), panel = $(".panel"), list = $(".messages"), chips = $(".chips");
    var statusEl = $(".status"), form = $(".composer"), input = $(".composer input"), sendBtn = $(".send");
    var links = $(".links");
    $(".title").textContent = cfg.name;
  
    function el(tag, cls, text) {
      var n = document.createElement(tag);
      if (cls) { n.className = cls; }
      if (text != null) { n.textContent = text; }
      return n;
    }
    function appendInline(parent, parts) {
      parts.forEach(function (p) {
        parent.appendChild(p.t === "strong" ? el("strong", null, p.v) : document.createTextNode(p.v));
      });
    }
    function renderRich(container, text) {
      parseRich(text).forEach(function (b) {
        if (b.type === "list") {
          var ul = el("ul");
          b.items.forEach(function (inline) { var li = el("li"); appendInline(li, inline); ul.appendChild(li); });
          container.appendChild(ul);
        } else {
          var p = el("p"); appendInline(p, b.inline); container.appendChild(p);
        }
      });
    }
    function bubble(role, text, extra) {
      var b = el("div", "msg " + role + (extra ? " " + extra : ""));
      if (role === "bot") { renderRich(b, text); } else { b.textContent = text; }
      list.appendChild(b);
      list.scrollTop = list.scrollHeight;
      return b;
    }
    function remember(role, text) {
      messages.push({ role: role, text: text });
      messages = messages.slice(-40);
      store("aurora_msgs", JSON.stringify(messages));
    }
  
    var typingEl = null;
    function showTyping(label) {
      if (!typingEl) {
        typingEl = el("div", "msg bot typing");
        var dots = el("span", "dots");
        dots.appendChild(el("span")); dots.appendChild(el("span")); dots.appendChild(el("span"));
        typingEl.appendChild(dots);
        typingEl.appendChild(el("span", "typing-text"));
        list.appendChild(typingEl);
      }
      typingEl.querySelector(".typing-text").textContent = label || "";
      list.scrollTop = list.scrollHeight;
    }
    function hideTyping() { if (typingEl) { typingEl.remove(); typingEl = null; } }
  
    var QUICK = [
      ["Book an appointment", "I want to book an appointment"],
      ["Fees", "What are your consultation fees?"],
      ["Timings", "What are your timings?"],
      ["Where are you?", "Where is the clinic located?"]
    ];
    function refreshChips() {
      chips.replaceChildren();
      var started = messages.some(function (m) { return m.role === "user"; });
      if (started) { chips.hidden = true; return; }
      chips.hidden = false;
      QUICK.forEach(function (q) {
        var b = el("button", "chip", q[0]);
        b.type = "button";
        b.addEventListener("click", function () { sendMessage(q[1]); });
        chips.appendChild(b);
      });
    }
    function setStatus(data) {
      if (data && data.verified && data.phone_masked) {
        statusEl.textContent = "Your number " + data.phone_masked + " is verified for this chat.";
        statusEl.hidden = false;
      } else {
        statusEl.hidden = true;
      }
    }
    if (cfg.phone || cfg.whatsapp) {
      if (cfg.phone) {
        var call = el("a", null, "Call us"); call.href = "tel:" + cfg.phone; links.appendChild(call);
      }
      if (cfg.whatsapp) {
        var wa = el("a", null, "WhatsApp"); wa.href = "https://wa.me/" + cfg.whatsapp;
        wa.target = "_blank"; wa.rel = "noopener noreferrer"; links.appendChild(wa);
      }
      links.hidden = false;
    }
  
    // ---------- talking to the server ----------
    function headers() {
      var h = { "Content-Type": "application/json" };
      if (cfg.apiKey) { h["x-api-key"] = cfg.apiKey; }
      return h;
    }
    function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
    function callHint() { return cfg.phoneLabel ? "call the clinic on " + cfg.phoneLabel : "call the clinic"; }
    class ChatError extends Error {}
  
    function friendly(status, data) {
      var detail = data && typeof data.detail === "string" ? data.detail : "";
      if (status === 401 || status === 403) { return "This chat is not set up correctly. Please " + callHint() + "."; }
      if (status === 429 || status === 400 || status === 503) { return detail || "Please try again in a moment."; }
      return "Something went wrong on our side. Please try again, or " + callHint() + ".";
    }
  
    async function postChat(message) {
      for (var attempt = 0; attempt < 12; attempt++) {
        var ctrl = new AbortController();
        var timer = setTimeout(function () { ctrl.abort(); }, 90000);
        var res;
        try {
          res = await fetch(cfg.apiUrl + "/chat", {
            method: "POST", headers: headers(), signal: ctrl.signal,
            body: JSON.stringify({ message: message, session_id: sid })
          });
        } catch (err) {
          clearTimeout(timer);
          if (err && err.name === "AbortError") {
            throw new ChatError("That is taking too long. Please try again, or " + callHint() + ".");
          }
          if (attempt === 0) { showTyping("Connecting..."); await sleep(Math.min(3000, cfg.retryMs)); continue; }
          throw new ChatError("I could not reach the clinic assistant. Please check your internet connection, or " + callHint() + ".");
        }
        clearTimeout(timer);
        var data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        if (res.ok && data && typeof data.answer === "string") { return data; }
        if (res.status === 503 && (!data || /waking up/i.test(data.detail || ""))) {
          showTyping("Waking up the assistant, one moment...");
          await sleep(cfg.retryMs);
          continue;
        }
        throw new ChatError(friendly(res.status, data));
      }
      throw new ChatError("The assistant is taking too long to start. Please try again in a minute, or " + callHint() + ".");
    }
  
    var busy = false;
    async function sendMessage(text) {
      text = String(text || "").trim();
      if (!text || busy) { return; }
      busy = true; input.disabled = true; sendBtn.disabled = true;
      bubble("user", text); remember("user", text); refreshChips();
      input.value = "";
      showTyping("");
      try {
        var data = await postChat(text);
        sid = data.session_id; store("aurora_sid", sid);
        hideTyping();
        bubble("bot", data.answer); remember("bot", data.answer);
        setStatus(data);
      } catch (err) {
        hideTyping();
        bubble("bot", err instanceof ChatError ? err.message : "Something went wrong. Please try again, or " + callHint() + ".", "error");
      } finally {
        busy = false; input.disabled = false; sendBtn.disabled = false;
        if (!panel.hidden) { input.focus(); }
      }
    }
  
    function greet() {
      bubble("bot", cfg.greeting); remember("bot", cfg.greeting); refreshChips();
    }
    function resetChat() {
      if (sid) {
        try { fetch(cfg.apiUrl + "/reset", { method: "POST", headers: headers(), body: JSON.stringify({ session_id: sid }) }).catch(function () {}); } catch (e) {}
      }
      sid = null; messages = [];
      store("aurora_sid", null); store("aurora_msgs", null);
      hideTyping(); list.replaceChildren(); statusEl.hidden = true;
      greet();
    }
    function open(opts) {
      panel.hidden = false; launcher.hidden = true;
      if (opts && opts.send) { sendMessage(opts.send); } else { input.focus(); }
    }
    function close() { panel.hidden = true; launcher.hidden = false; launcher.focus(); }
  
    // ---------- wiring ----------
    launcher.addEventListener("click", function () { open(); });
    form.addEventListener("submit", function (e) { e.preventDefault(); sendMessage(input.value); });
    panel.addEventListener("click", function (e) {
      var act = e.target && e.target.getAttribute && e.target.getAttribute("data-act");
      if (act === "close") { close(); }
      else if (act === "reset") { resetChat(); }
      else if (act === "expand") { panel.classList.toggle("expanded"); }
    });
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") { close(); } });
  
    if (messages.length) {
      messages.forEach(function (m) { bubble(m.role === "user" ? "user" : "bot", m.text); });
      refreshChips();
    } else {
      greet();
    }
  
    function mount() {
      document.body.appendChild(host);
      setTimeout(function () { try { fetch(cfg.apiUrl + "/health").catch(function () {}); } catch (e) {} }, 1500);   // wake a sleeping server while the visitor reads the page
    }
    if (document.body) { mount(); } else { document.addEventListener("DOMContentLoaded", mount); }
  
    window.AuroraChat = { open: open, close: close, send: function (t) { open({ send: t }); }, reset: resetChat };
  })();