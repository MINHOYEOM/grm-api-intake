/* 첫 화면의 회원 기능 배너(partials/member_banner.html) — 로그인한 브라우저에서만 일한다.
   등록 여부는 마이페이지와 같은 코드(GRM_MEMBER_DATA.registration)로 읽는다. 여기서 따로 판정하지 않는다.
   새 소식 수는 적지 않는다 — 마지막으로 본 때의 기록이 없어 셀 수 없다. '소식 보기'로만 잇는다.
   로그인하지 않은 방문자는 회원 파일을 받지 않는다. 브라우저에 두는 것은 카드를 보였는지뿐이고 회사 이름은 두지 않는다. */
(function () {
  "use strict";
  var box = document.getElementById("grm-mb"), AUTH = "grm-public-auth-v1", SEEN = "grm-mc-home", started = false, turn = 0;
  if (!box) return;
  var line = box.querySelector(".mb-line"), name = line.querySelector("b"), go = line.querySelector("a"), ME = go.getAttribute("href");

  function store(v) { try { if (v) localStorage.setItem(SEEN, v); else localStorage.removeItem(SEEN); } catch (e) { /* 저장을 막은 브라우저 */ } }
  function signedIn() { try { return !!localStorage.getItem(AUTH); } catch (e) { return false; } }
  function lined() { return box.classList.contains("is-line"); }
  function row(text, ko, link, href) {
    name.textContent = text;
    if (ko) name.setAttribute("lang", "ko"); else name.removeAttribute("lang");
    go.textContent = go.getAttribute("data-" + link); go.setAttribute("href", href);
  }
  // 이미 잡은 자리의 크기는 바꾸지 않는다. 한 줄 자리였으면 다른 상태도 한 줄로 보이고, 카드는 다음 방문부터다.
  function guest() {
    store("");
    if (lined()) { row(name.getAttribute("data-text"), false, "how", go.getAttribute("data-intro")); box.className = "mb is-line"; } else box.className = "mb";
  }
  function unregistered() {
    store("card");
    if (lined()) { row(name.getAttribute("data-text"), false, "add", ME); box.className = "mb is-line"; } else box.className = "mb is-member";
  }
  function registered(c) {
    store("");
    row(c.name.replace(/\s*(\(주\)|주식회사)\s*/g, " ").trim(), true, "see", ME);
    box.className = "mb is-line";
  }
  // 등록 여부를 읽지 못했으면 등록하지 않은 것으로 말하지 않는다.
  function unknown() { row("", false, "me", ME); box.className = "mb is-line"; }

  function load(files, done, fail) {
    var left = files.length;
    if (!left) { fail(); return; }
    files.forEach(function (src) {
      var s = document.createElement("script");
      s.src = src; s.async = false;   // 적힌 차례대로 실행한다
      s.onload = function () { if (!--left) done(); };
      s.onerror = fail;
      document.head.appendChild(s);
    });
  }
  function start() {
    if (started) return;
    started = true;
    load((box.getAttribute("data-files") || "").split(" ").filter(Boolean), function () {
      var D = window.GRM_MEMBER_DATA, who;
      if (!D) { unknown(); return; }
      D.onSession(function (u) {
        var id = u ? u.id : null, mine;
        if (id === who) return;   // 토큰만 새로 받은 때
        who = id; mine = ++turn;
        if (!u) { guest(); return; }
        D.registration().then(function (r) {
          if (mine !== turn) return;
          if (r && r.company) registered(r.company); else unregistered();
        }, function () { if (mine === turn) unknown(); });
      });
    }, unknown);
  }
  if (signedIn()) start();
  else {
    store("");
    // 이 화면에서 로그인하면 supabase-js 가 같은 이름의 통로로 알린다.
    try { new BroadcastChannel(AUTH).onmessage = function (e) { if (e.data && e.data.event === "SIGNED_IN") start(); }; } catch (e) { /* 통로가 없는 브라우저: 다음에 열 때 바뀐다 */ }
  }
})();
