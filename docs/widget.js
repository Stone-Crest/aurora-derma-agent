/*! Aurora clinic chat widget. Add one line to any page:
    <script src="widget.js" defer data-api="https://YOUR-SERVER" data-name="Clinic name" data-color="#1a6b5a"
            data-phone="+91 90000 00000" data-whatsapp="919000000000"></script>
   Everything the visitor or the bot types is shown as plain text (never as HTML). */
   (function () {
    "use strict";
    if (window.AuroraChat) { return; }
  
    var scriptEl = document.currentScript || document.querySelector("script[data-api]");
    var ds = (scriptEl && scriptEl.dataset) || {};
  
    function cleanColor(v) { return /^#[0-9a-fA-F]{3,8}$/.test(v || "") ? v : "#1a6b5a"; }
    var cfg = {
      apiUrl: (ds.api || (ds.pagesOrigin === window.location.origin && ds.pagesApi) || window.location.origin).replace(/\/+$/, ""),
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
  
    // Keep conversation and identifiers in memory only. Remove legacy cached messages.
    try { sessionStorage.removeItem("aurora_msgs"); sessionStorage.removeItem("aurora_sid"); } catch (_) {}
    var sid = null, state = {}, busy = false, version = 0;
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
      '.chips{max-height:165px;overflow:auto;display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px 0;background:#f6f7f8}' +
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
      '<header><div class="titles"><strong class="title"></strong><span class="sub">Clinic assistant</span></div>' +
      '<button class="icon" type="button" data-act="reset" aria-label="Start a new chat" title="New chat">&#8635;</button>' +
      '<button class="icon" type="button" data-act="expand" aria-label="Make the chat bigger" title="Bigger">&#10530;</button>' +
      '<button class="icon" type="button" data-act="close" aria-label="Close chat" title="Close">&#10005;</button></header>' +
      '<p class="notice">Use fictional details in demos. No medical advice. In an emergency call 112.</p>' +
      '<div class="messages" role="log" aria-live="polite"></div>' +
      '<div class="chips"></div><p class="status" hidden></p>' +
      '<form class="composer"><input type="text" maxlength="1000" placeholder="Type your message" aria-label="Your message" autocomplete="off" enterkeyhint="send">' +
      '<button class="send" type="submit">Send</button></form>' +
      '<form class="composer verify" hidden><input type="password" autocomplete="one-time-code" aria-label="Verification code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required placeholder="6-digit code"><button class="send" type="submit">Verify</button></form>' +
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
  
    var verify = $(".verify"), pin = $(".verify input");
    function choice(label, callback) {
      var b = el("button", "chip", label);
      b.type = "button";
      b.onclick = callback;
      chips.appendChild(b);
    }
    function refreshChips() {
      chips.replaceChildren();
      var stage = state.step || "chat";
      form.hidden = ["review", "second","otp"].includes(stage);
      verify.hidden = stage !== "otp";
      input.placeholder = stage === "phone" ? "Mobile number" : stage === "otp" ? "Use the separate code field below" : "Type your message";
      if (form.hidden && stage!=="otp") {
        choice(stage === "review" ? "Confirm & verify" : "Confirm second visit", function(){ request("/confirm"); });
      }
      var quick = ["chat", "receipt"].includes(stage) ?
        ["Book an appointment", "Reschedule", "Cancel appointment", "Fees", "Timings", "Where are you?"] :
        (state.choices || []).concat(["Discard request"]);
      quick.forEach(function(q){ choice(q,function(){ sendMessage(q); }); });
      statusEl.hidden = !(state.demo_code || state.verified);
      statusEl.textContent = state.demo_code ? "Demo code · " + state.demo_code : state.verified ? "Verified · " + state.phone_masked : "";
      list.scrollTop = list.scrollHeight;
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
    function headers() { return {"Content-Type":"application/json"}; }
    async function request(route, value) {
      if (busy) return;
      var generation = version;
      busy = true;
      var payload = {session_id: sid};
      if (route === "/chat") {
        payload.message = value;
        if (state.step === "phone") bubble("user","Mobile number provided");
        else if (/^(?:\d{4}-\d{2}-\d{2}|AUR-[A-F0-9]{8})$/i.test(value) || !/\d(?:[ .-]?\d){5,}/.test(value.normalize("NFKC"))) bubble("user", value);
      } else {
        payload.token = state.token;
        if (route === "/verify") payload.code = value;
      }
      input.value = ""; pin.value = "";
      input.disabled = pin.disabled = sendBtn.disabled = true;
      showTyping("One moment…");
      var ctrl = new AbortController(), timer = setTimeout(function(){ctrl.abort();}, 90000);
      try {
        var res = await fetch(cfg.apiUrl + route, {method:"POST", headers:headers(),
                    signal:ctrl.signal, body:JSON.stringify(payload)});
        var data = await res.json();
        if (version !== generation) return;
        hideTyping();
        if (!res.ok) {
          if (res.status === 409) state = {};
          bubble("bot", typeof data.detail === "string" ? data.detail : "Please check the input and try again.", "error");
        } else {
          if(data.step !== "alert") { state=data; sid=data.session_id; }
          bubble("bot",data.answer);
        }
      } catch (_) {
        if (generation === version) {
          hideTyping();
          bubble("bot", route === "/chat" ? "Connection lost. Please try again." :
            "Could not retrieve the outcome. Retry this same step to retrieve the receipt or contact reception before starting over.", "error");
        }
      } finally {
        clearTimeout(timer);
        if (generation === version) {
          busy = false;
          input.disabled = pin.disabled = sendBtn.disabled = false;
          refreshChips();
          if(!panel.hidden) (verify.hidden ? input : pin).focus();
        }
      }
    }
    verify.onsubmit = function(e) { e.preventDefault(); if(pin.value.length === 6) request("/verify",pin.value); };
    function sendMessage(t) {
      var text = String(t||"").trim();
      if(text) request("/chat", text);
    }
    function greet() { bubble("bot",cfg.greeting); refreshChips(); }
    function resetChat() {
      if (busy) return;
      version++;
      if (sid) fetch(cfg.apiUrl+"/reset",{method:"POST",headers:headers(),body:JSON.stringify({session_id:sid})}).catch(function(){});
      sid=null; state={}; input.value=pin.value=""; hideTyping(); list.replaceChildren(); greet();
    }
    function open(opts) {
      renew();
      panel.hidden = false; launcher.hidden = true;
      if (opts && opts.send) { sendMessage(opts.send); } else { input.focus(); }
    }
    function close() { pin.value=""; panel.hidden = true; launcher.hidden = false; launcher.focus(); }
  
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
  
    greet();
    var idle;
    function renew() {
      clearTimeout(idle);
      idle = setTimeout(function(){ if (!busy) { resetChat(); close(); } else renew(); }, 15 * 60 * 1000);
    }
    panel.addEventListener("input",renew);
    panel.addEventListener("click",renew);
    function mount() {
      document.body.appendChild(host);
      setTimeout(function () { try { fetch(cfg.apiUrl + "/health").then(function(r){return r.json();}).then(function(h){
        $(".sub").textContent=(h.mode==="preview" ? "Guided preview" : "AI assistant")+(h.otp_mode==="demo" ? " · simulated SMS" : "");
      }).catch(function () {}); } catch (e) {} }, 1500);   // wake a sleeping server while the visitor reads the page
    }
    if (document.body) { mount(); } else { document.addEventListener("DOMContentLoaded", mount); }
  
    window.AuroraChat = { open: open, close: close, send: function (t) { open({ send: t }); }, reset: resetChat };
  })();
