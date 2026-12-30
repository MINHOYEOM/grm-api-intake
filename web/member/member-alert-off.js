/* 알림 메일 하단의 '알림 메일 끄기' — /me/#off=<열쇠> 로 온다. 로그인 없이 버튼 한 번으로 끈다.
   열쇠는 주소의 # 뒤에만 있다(서버·방문 기록에 가지 않는다). 읽자마자 주소에서 지운다(#alerts 로 바꾼다).
   메일 앱·보안 검사가 링크를 미리 열어도 꺼지지 않게, 끄기는 누를 때만 보낸다.
   부르는 곳은 member-alert-off 함수 하나다. 열쇠로 할 수 있는 일은 끄기뿐이다. */
(function (root) {
  "use strict";
  var doc = root.document, loc = root.location;
  if (!doc || !loc) return;
  var m = /^#off=([0-9a-fA-F-]{36}\.[A-Za-z0-9_-]{20,80})$/.exec(loc.hash || "");
  if (!m) return;
  var token = m[1];
  try { root.history.replaceState(root.history.state, "", loc.pathname + loc.search + "#alerts"); } catch (e) { /* 주소를 못 바꿔도 끄기는 된다 */ }
  var EN = doc.documentElement.lang === "en";
  function T(ko, en) { return EN ? en : ko; }
  var cfg = doc.getElementById("grm-reactions-cfg");
  var url = ((cfg && cfg.getAttribute("data-url")) || "").replace(/\/+$/, ""), key = (cfg && cfg.getAttribute("data-key")) || "";
  if (!url || !key || !root.fetch) return;

  function el(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; }
  var box = el("section", "mc-sec mc-off"), h = el("h2", null, T("알림 메일 끄기", "Turn off email alerts"));
  var say = el("p", "mc-m"), btn = el("button", "mc-ok", T("알림 메일 끄기", "Turn off email alerts"));
  box.setAttribute("aria-labelledby", "mc-off-h"); h.id = "mc-off-h"; h.tabIndex = -1;
  btn.type = "button"; say.setAttribute("role", "status");
  box.appendChild(h); box.appendChild(btn); box.appendChild(say);
  var busy = false;
  btn.addEventListener("click", function () {
    if (busy) return;
    busy = true; btn.disabled = true; say.textContent = T("끄는 중", "Turning off");
    root.fetch(url + "/functions/v1/member-alert-off", {
      method: "POST", headers: { "Content-Type": "application/json", apikey: key, Authorization: "Bearer " + key },
      body: JSON.stringify({ t: token })
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d || !d.ok) throw new Error("off");
      box.removeChild(btn);
      say.textContent = T("알림 메일을 껐습니다. 마이페이지에서 다시 켤 수 있습니다.", "Email alerts are off. You can turn them on again on My page.");
    }).catch(function () {
      busy = false; btn.disabled = false;
      say.textContent = T("끄지 못했습니다. 로그인한 뒤 아래 알림 메일에서 끌 수 있습니다.", "Could not turn them off. Sign in and turn them off under Email alerts below.");
    });
  });
  function mount() {
    var at = doc.querySelector("main") || doc.body;
    if (!at) return;
    at.insertBefore(box, at.firstChild);
    h.focus({ preventScroll: true });
  }
  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", mount); else mount();
})(this);
