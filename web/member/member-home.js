/* 첫 화면의 회원 구역(partials/member_banner.html) — 로그인한 브라우저에서만 일한다.
   등록한 회사와 보일 줄은 마이페이지와 같은 코드(GRM_MEMBER_DATA)로 읽는다. 품목 목록은 부르지 않는다.
   보일 것이 없거나 읽지 못하면 구역을 보이지 않는다. 등록하지 않은 것으로도, 해당 없음으로도 말하지 않는다.
   로그인하지 않은 방문자는 회원 파일을 받지 않는다. 브라우저에 두는 것은 지난번 줄 수뿐이고 회사 이름은 두지 않는다. */
(function () {
  "use strict";
  var box = document.getElementById("grm-mb"), AUTH = "grm-public-auth-v1", SEEN = "grm-mc-home", started = false, turn = 0;
  if (!box) return;
  var EN = document.documentElement.lang === "en", name = box.querySelector(".mb-h b"), list = box.querySelector(".mb-m ul");
  function T(k, e) { return EN ? e : k; }
  function store(v) { try { if (v) localStorage.setItem(SEEN, v); else localStorage.removeItem(SEEN); } catch (e) { /* 저장을 막은 브라우저 */ } }
  function signedIn() { try { return !!localStorage.getItem(AUTH); } catch (e) { return false; } }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) { n.textContent = text; if (EN && /[가-힣]/.test(text)) n.setAttribute("lang", "ko"); }
    return n;
  }
  // 좁은 화면에서는 이 구역이 본문 사이에 있어, 늦게 온 답이 아래 내용을 민다. 이미 보이는 자리는 높이를 바꾸지 않는다:
  // 잡아 둔 줄 수(is-n0~3, 처음 여는 브라우저는 3)만큼만 보이고, 새 줄 수는 적어 두어 다음에 열 때 자리를 맞춘다.
  function held() {
    if (!window.matchMedia || !matchMedia("(max-width:999px)").matches) return null;
    var m = /is-n([0-3])/.exec(box.className), off = m && m[1] === "0" || /is-none/.test(box.className), at = off ? box.previousElementSibling : box, r = at && at.getBoundingClientRect();
    return !r || (off ? r.bottom : r.top) >= window.innerHeight ? null : { n: m ? +m[1] : 0, off: off, cls: m ? " is-n" + m[1] : "" };
  }
  function empty() { name.textContent = list.textContent = ""; }
  function guest() { var h = held(); store(signedIn() ? "g" : ""); empty(); box.className = h && h.off ? "mb is-none" : "mb is-guest" + (h ? h.cls : ""); }
  function none(keep) { var h = held(); if (!keep) store("0"); empty(); box.className = h && !h.off ? "mb is-wait" + h.cls : "mb is-none"; }
  function left(n) { return n === 0 ? T("오늘", "today") : T(n + "일 남음", n + (n === 1 ? " day left" : " days left")); }
  function begins(n) { return T(n + "일 후 처분 시작", "In " + n + (n === 1 ? " day" : " days")); }
  function member(c, rows) {
    var h = held();
    empty(); store(String(rows.length));
    if (h && h.off) { box.className = "mb is-none"; return; }
    name.textContent = c.name.replace(/\s*(\(주\)|주식회사)\s*/g, " ").trim();
    if (EN) name.setAttribute("lang", "ko");
    (h ? rows.slice(0, h.n) : rows).forEach(function (r) {
      var li = el("li"), sub = el("div");
      li.appendChild(el("b", "", T(r.title, r.title_en || r.title)));
      sub.appendChild(el("span", "", (r.due ? T("기한", "Deadline") : T(r.kind, r.kind_en || r.kind)) + " " + r.date));
      if (r.days != null) sub.appendChild(el("span", r.due && r.days <= 7 ? "mb-hot" : "", r.due ? left(r.days) : begins(r.days)));
      else if (T(r.why, r.why_en)) sub.appendChild(el("span", "", T(r.why, r.why_en)));
      li.appendChild(sub); list.appendChild(li);
    });
    box.className = "mb is-member" + (h ? h.cls : "");
  }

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
      if (!D) { none(true); return; }
      D.onSession(function (u) {
        var id = u ? u.id : null, mine, c;
        if (id === who) return;   // 토큰만 새로 받은 때
        who = id; mine = ++turn;
        if (!u) { guest(); return; }
        D.registration().then(function (r) {
          c = r && r.company;
          return c && mine === turn ? D.soon(c) : null;
        }).then(function (rows) {
          if (mine !== turn) return;
          if (!c) guest(); else if (rows.length || (held() || {}).n) member(c, rows); else none();
        }).catch(function () { if (mine === turn) none(true); });
      });
    }, function () { none(true); });
  }
  if (signedIn()) start();
  else {
    store("");
    // 이 화면에서 로그인하면 supabase-js 가 같은 이름의 통로로 알린다.
    try { new BroadcastChannel(AUTH).onmessage = function (e) { if (e.data && e.data.event === "SIGNED_IN") start(); }; } catch (e) { /* 통로가 없는 브라우저: 다음에 열 때 바뀐다 */ }
  }
})();
