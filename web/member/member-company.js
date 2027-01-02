/* 회원 마이페이지 — 회사 등록·규제 현황·허가 품목 화면. 화면에 쓰는 말은 여기의 T(국문, 영문)로만 정한다.
   자료는 GRM_MEMBER_DATA(member-company-data.js)로만 부른다. 글은 전부 textContent 로 넣는다.
   주소에는 화면 종류와 고른 시그널 종류만 남기고(#product, #signals/regs) 어느 제품·시그널인지는 history.state 에 둔다.
   기존 구역(저장·관심 업체·퀴즈)은 만들지 않고 탭 안으로 옮기기만 한다. */
(function () {
  "use strict";
  var D = window.GRM_MEMBER_DATA, main = document.getElementById("grm-me");
  if (!D || !main) return;
  var EN = document.documentElement.lang === "en";
  function T(ko, en) { return EN ? en : ko; }
  function N(n) { return Number(n).toLocaleString("en-US"); }
  function cnt(n, one) { return EN ? N(n) + " " + one + (n === 1 ? "" : "s") : N(n) + "개"; }
  var SOON = 90, NEW = 30, MANY = 50, FEW = 5, REFS = 3, HOT = 7;

  function el(tag, attrs) {
    var n = document.createElement(tag), a = attrs || {};
    Object.keys(a).forEach(function (k) {
      if (a[k] == null || a[k] === false) return;
      if (k === "on") Object.keys(a.on).forEach(function (e) { n.addEventListener(e, a.on[e]); });
      else if (k === "class") n.className = a[k];
      else n.setAttribute(k, a[k] === true ? "" : a[k]);
    });
    for (var i = 2; i < arguments.length; i++) add(n, arguments[i]);
    return n;
  }
  function add(n, c) {
    if (c == null || c === false || c === "") return;
    if (Array.isArray(c)) c.forEach(function (x) { add(n, x); });
    else n.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
  }
  function ic(n) { return el("i", { "class": "ti ti-" + n, "aria-hidden": "true" }); }
  // 식약처 글은 국문 그대로다 — 영문 화면에서는 낭독기가 국문으로 읽게 표시한다.
  function ko(tag, cls, text) { return el(tag, { "class": cls, lang: EN && /[가-힣]/.test(text || "") ? "ko" : null }, text); }

  var DAY = 86400000;
  function today() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }
  function daysTo(d) { return Math.round((Date.parse(d) - Date.parse(today())) / DAY); }
  function cntDay(n) { return N(n) + (n === 1 ? " day" : " days"); }
  function left(d) {
    var n = daysTo(d);
    return n < 0 ? T("기한 종료", "closed") : n === 0 ? T("오늘", "today") : T(N(n) + "일 남음", cntDay(n) + " left");
  }
  function stamp(iso) {
    var t = Date.parse(iso || "");
    if (!t) return "";
    var s = new Date(t + 9 * 3600000).toISOString();
    return s.slice(0, 10) + " " + s.slice(11, 16) + (EN ? " KST" : "");
  }

  function cname(c) { return c.name.replace(/\s*(\(주\)|주식회사)\s*/g, " ").trim(); }
  function tx(o, k) { return (EN && o[k + "_en"]) || o[k] || ""; }
  var STATUS = { active: T("정상", "Active"), expired: T("유효기간만료", "Expired"), withdrawn: T("취하·취소", "Withdrawn"), discontinued: T("판매 중단", "Discontinued"), tentative: T("잠정승인", "Tentative approval") };
  // 식약처가 정한 몇 가지 말만 영문으로 옮기고, 모르는 말은 원문 그대로 둔다.
  var WORD = { "전문의약품": "Prescription", "일반의약품": "OTC", "완제의약품": "Finished product", "원료의약품": "Drug substance", "허가": "Approved", "신고": "Notified" };
  function word(s) { return EN ? WORD[s] || s : s; }
  function doseOf(p) { return p.dose ? T(p.dose.ko, p.dose.en) : ""; }
  function kinds(p) { return [doseOf(p), word(p.otc), p.exported ? T("수출용", "For export") : ""].filter(Boolean); }
  function pstatus(p) { return STATUS[p.status] || p.status_raw || T("상태 확인 필요", "Status to confirm"); }
  // 허가 자료의 영문 주성분은 이름만 나열돼 있다. 성분이 하나일 때만 짝이 확실하다.
  function ingr(p, name) { return EN && p && p.actives.length === 1 && p.actives_en.length === 1 && p.actives[0].name === name ? p.actives_en[0] : name; }

  // ── 화면 이동 ─────────────────────────────────────────────
  var TABS = [["signals", T("규제 현황", "Regulatory status")], ["products", T("허가 품목", "Licensed products")], ["firms", T("관심 업체", "Watchlist")],
    ["saved", T("저장", "Saved")], ["quiz", T("퀴즈", "Quiz")]];
  var TAB_OF = { signals: "signals", signal: "signals", register: "signals", products: "products", product: "products", firms: "firms", saved: "saved", quiz: "quiz" };
  var user, company = null, reg = "wait", state = null, turn = 0;
  function blankFilter() { return { q: "", a: 12, b: 12, u: 12, e: 12, qa: 50, land: "" }; }
  var filter = blankFilter();
  var mail = {}, jumped = false, bell = el("section", { id: "alerts", "class": "mc-sec mc-bell" }), lost = el("section");
  var root = el("div", { "class": "mc", id: "mc" }), nav = el("nav", { "class": "mc-tabs", "aria-label": T("마이페이지", "My page") });
  var view = el("div", { "class": "mc-view" }), live = el("p", { "class": "mc-sr", role: "status" });

  function here() {
    var v = location.hash.slice(1), s = (history.state && history.state.mc) || {};
    // 고른 종류는 주소에 둔다(#signals/regs) — 새로 고침과 뒤로 가기에 남는다. 상세에서는 돌아갈 종류만 기록에 둔다.
    var at = /^signals\/([a-z]+)$/.exec(v);
    if (at) return { v: "signals", f: at[1] };
    if (!TAB_OF[v]) return { v: "signals", f: "" };
    if ((v === "product" || v === "signal") && !s.id) return { v: v + "s" };
    return { v: v, id: s.id, f: s.f || "" };
  }
  function go(v, id) {
    history.pushState({ mc: { id: id, f: v === "signal" ? here().f : "" } }, "", "#" + v);
    fresh();
    show(true);
  }
  function link(cls, v, id, text, k) {
    return el("a", { "class": cls, href: "#" + v, "data-k": k, on: { click: function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault(); go(v, id);
    } } }, text);
  }
  function button(cls, text, fn, k, name) { return el("button", { type: "button", "class": cls, "data-k": k, "aria-label": name, on: { click: fn } }, text); }
  var keep = null;   // 다시 그릴 때 초점을 돌려줄 자리
  var ANY = "a,button,select,input,summary";
  function put(nodes) {
    // 다시 그려도 키보드 위치와 보던 자리를 잃지 않게 한다.
    var a = document.activeElement, on = a && a !== view && view.contains(a), k = keep || (on ? a.getAttribute("data-k") : null), y = on ? a.getBoundingClientRect().top : null;
    var text = on && !k ? a.tagName + a.textContent : "", at = on ? [].indexOf.call(view.querySelectorAll(ANY), a) : -1, to = null;
    keep = null;
    view.textContent = "";
    add(view, nodes);
    if (!k && at < 0) return;
    [].forEach.call(view.querySelectorAll(ANY), function (n, i) {
      if (k ? n.getAttribute("data-k") === k && !to : n.tagName + n.textContent === text && (!to || Math.abs(i - at) < Math.abs(to.i - at))) to = { n: n, i: i };
    });
    if (to) {
      to.n.focus({ preventScroll: true });
      if (y != null) window.scrollBy({ top: to.n.getBoundingClientRect().top - y, behavior: "instant" });
      return;
    }
    var h = view.querySelector("h1"); if (h) h.tabIndex = -1; if (h) h.focus({ preventScroll: true });
  }
  function h1(text, lang) { return el("h1", { tabindex: "-1", lang: lang }, text); }

  // ── 기존 구역을 탭으로 옮기기 ─────────────────────────────
  var panels = {};
  function adopt() {
    var groups = [], cur = null, first = main.querySelector("h1");
    [].slice.call(main.children).forEach(function (n) {
      if (n.tagName === "H2") { cur = [n]; groups.push(cur); }
      else if (cur) cur.push(n);
    });
    function panel(name, label, ids) {
      var p = panels[name] = el("section", { "class": "mc-old", hidden: true, "aria-label": label }, el("h1", { "class": "mc-sr", tabindex: "-1" }, label));
      ids.forEach(function (id) {
        groups.forEach(function (g) {
          if (g.some(function (n) { return n.id === id; })) g.forEach(function (n) { p.appendChild(n); });
        });
      });
      return p;
    }
    var head = document.getElementById("grm-me-head");
    var list = [panel("firms", TABS[2][1], ["grm-my-firms", "grm-my-interests"]), panel("saved", TABS[3][1], ["grm-my-terms", "grm-my-scraps"]), panel("quiz", TABS[4][1], ["grm-growth"])];
    if (head) panels.saved.insertBefore(head, panels.saved.children[1]);
    if (first) { if (first.nextElementSibling && first.nextElementSibling.tagName === "P") first.nextElementSibling.remove(); first.remove(); }
    add(root, [nav, live, view, list]);
    main.insertBefore(root, main.firstChild);
    document.documentElement.setAttribute("data-mc-page", "");   // 이 화면에는 아래 구독 띠를 띄우지 않는다(member-company.css). 위쪽 구독 단추는 그대로다
  }

  // 등록 전에는 탭이 없다. 저장·관심 업체·퀴즈를 열었을 때만 '회사 등록'으로 돌아갈 탭을 둔다.
  // 확인하는 동안에는 이 브라우저에서 규제 현황을 본 적이 있을 때만 탭 자리를 미리 잡는다.
  function drawTabs(on) {
    var wait = user === undefined || !!user && reg === "wait", full = !!company || !!user && reg === "error" || wait && !!mark();
    nav.textContent = "";
    nav.hidden = !full && !panels[on];
    TABS.forEach(function (t) {
      if (t[0] === "products" && on !== t[0] && state && state.company === company && tabless()) return;   // 제품이 없는 제조사, 의약외품만 가진 회사(253)
      if (!full && t[0] === "products") return;
      var a = link("mc-tab", t[0], null, !full && t[0] === "signals" ? T("회사 등록", "Add a company") : t[1]);
      if (t[0] === on) a.setAttribute("aria-current", "page");
      nav.appendChild(a);
    });
  }

  // ── 상태 화면 ─────────────────────────────────────────────
  // 등록한 회사이면 이름을 먼저, 품목 수는 품목이 오는 대로 보인다. 규제 정보를 기다리지 않는다.
  function waiting(mine, top) {
    var p = el("p", { "class": "mc-wait" }, T("조회 중", "Loading")), n = top ? el("span") : null;
    put(top ? [el("header", { "class": "mc-top" }, el("div", null, ko("h1", null, cname(company)), el("p", { "class": "mc-meta" }, n, priv()))), p] : p);
    setTimeout(function () {
      if (mine === turn && p.isConnected) { p.textContent = T("응답 지연", "Response delayed"); live.textContent = p.textContent; }
    }, 8000);
    return function (act) { if (mine === turn && n && n.isConnected && act) n.textContent = actText(act); };
  }
  // 마지막으로 불러온 때는 시각만 이 브라우저에 둔다(회사·제품은 두지 않는다). 로그아웃하면 지운다.
  function mark(v) { try { if (v === undefined) return localStorage.getItem("grm-mc-at") || ""; if (v) localStorage.setItem("grm-mc-at", v); else localStorage.removeItem("grm-mc-at"); } catch (e) { /* 저장을 막은 브라우저 */ } return ""; }
  function failed(retry, what) {
    var t = what || (company ? T("규제 현황 조회 실패", "Could not load regulatory status") : T("등록 정보 조회 실패", "Could not load your registered company")), at = stamp(mark());
    put([company ? el("header", { "class": "mc-top" }, el("div", null, ko("h1", null, cname(company)), el("p", { "class": "mc-meta" }, priv()))) : h1(TABS[0][1]),
      el("section", { "class": "mc-sec mc-fail" }, el("h2", null, t), company && at ? el("p", { "class": "mc-m" }, T("마지막 조회 ", "Last loaded "), el("span", { "class": "mc-num" }, at)) : null, button("mc-ok", T("재조회", "Reload"), retry, "retry")), user && !D.local() ? bell : null]); jump();
    live.textContent = t;
  }
  function show(moved) {
    var h = here(), mine = ++turn, tab = TAB_OF[h.v];
    if (moved) { told1 = added; added = ""; }
    drawTabs(tab);
    document.documentElement.toggleAttribute("data-mc-reg", !company || h.v === "register");   // 등록하는 동안에는 오른쪽 위 뉴스레터 상자도 띄우지 않는다(reactions.js)
    Object.keys(panels).forEach(function (k) { panels[k].hidden = k !== tab; });
    view.hidden = !!panels[tab];
    if (panels[tab]) { view.textContent = ""; settle(moved, panels[tab]); return; }
    if (user === undefined || (user && reg === "wait")) { waiting(mine); return; }
    if (user && reg === "error") { failed(loadRegistration); return; }
    if (!user || !company || h.v === "register") { register(); settle(moved, view); return; }
    D.load(company, waiting(mine, h.v === "signals" || h.v === "products")).then(function (s) {
      if (mine !== turn) return;
      state = s; mark(s.loaded);
      if (h.v === "products" && tabless()) { history.replaceState(history.state, "", "#signals"); h = here(); tab = TAB_OF[h.v]; }
      drawTabs(tab);
      s.told = function () { if (state === s && company === s.company) cameLate(); };
      if (h.v === "product") { product(h.id, mine, moved); return; }
      if (h.v === "products") products(); else if (h.v === "signal") signal(h.id); else home();
      settle(moved, view); jump();
    }).catch(function () { if (mine === turn) failed(function () { show(); }); });
  }
  function settle(moved, box) {
    if (!moved) return;
    var h = box.querySelector("h1");
    if (h) h.tabIndex = -1;
    window.scrollTo({ top: 0, behavior: "instant" });
    if (h) h.focus({ preventScroll: true });
  }

  // ── 알림 메일 ─────────────────────────────────────────────
  // mail.d: 없음 = 아직 모름, null = 확인하지 못함. 켬·끔은 저장이 끝난 답으로만 바뀐다.
  function loadMail() {
    if (D.local()) return;   // 브라우저에만 두는 방식: 서버에 회사가 없어 메일을 보낼 수 없다. 칸을 두지 않는다
    var who = user;
    mail = {}; drawMail();
    D.alerts().then(function (d) {
      if (who !== user) return;
      mail.d = d; drawMail();
    }, function () { if (who === user) { mail.d = null; drawMail(); } });
  }
  function setMail(on) {
    var who = user;
    mail.busy = true; mail.err = ""; drawMail(); live.textContent = T("저장 중", "Saving");
    return D.setAlerts(on, EN ? "en" : "ko").then(function (d) {
      if (who !== user) return;
      mail = { d: d }; live.textContent = on ? T("알림 메일 수신 설정 완료", "Email alerts are on") : T("알림 메일 수신 해제 완료", "Email alerts are off"); drawMail();
    }, function (e) {
      if (who === user) {
        mail.busy = false;
        mail.err = e && e.blocked ? T("수신 거부 주소, 설정 불가", "Unsubscribed address. Alerts cannot be turned on")
          : on ? T("알림 메일 수신 설정 실패", "Could not turn on email alerts") : T("알림 메일 수신 해제 실패", "Could not turn off email alerts");
        live.textContent = mail.err; drawMail();
      }
      throw e;
    });
  }
  var LOST = { late: T("종료된 기한", "Closed deadline"), due7: T("기한 7일 전", "7 days before deadline"), due30: T("기한 30일 전", "30 days before deadline"),
    due90: T("기한 90일 전", "90 days before deadline"), "new": T("신규 규제 정보", "New item") };
  function drawMail() {
    var d = mail.d, had = bell.contains(document.activeElement);
    bell.textContent = ""; lost.textContent = "";
    var act = function (k, text, fn) { return button("mc-ok", text, fn, k); }, b = null;
    if (d === null) b = act("mail", T("재시도", "Retry"), loadMail);
    else if (d) b = act("mail", mail.busy ? T("저장 중", "Saving") : d.enabled ? T("알림 메일 수신 해제", "Turn off email alerts") : T("알림 메일 수신 설정", "Turn on email alerts"),
      function () { if (!mail.busy) setMail(!d.enabled).catch(function () { /* 화면에 이미 알렸다 */ }); });
    if (b && d && !d.enabled && !mail.busy) b.textContent = T("알림 메일 수신 설정", "Turn on email alerts");   // 고르지 않은 회원은 여기서 나중에 켠다
    add(bell, [el("h2", { tabindex: "-1" }, T("알림 메일", "Email alerts")),
      d === undefined ? el("p", { "class": "mc-m" }, T("조회 중", "Loading")) : d === null ? el("p", null, T("알림 메일 상태 조회 실패", "Could not load email alert status"))
        : facts([[T("수신 주소", "Recipient"), user && user.email], [T("상태", "Status"), !d.enabled ? T("미수신", "Off") : d.reason === "bounce" ? T("반송", "Bounced") : d.reason === "unsubscribed" ? T("수신 거부 주소", "Unsubscribed address") : T("수신 중", "On")],
          [T("마지막 발송", "Last delivered"), d.last_ok], [T("발송 시점", "Sent on"), T("신규 규제 정보 확인일, 기한 90일·30일·7일 전", "New items; 90, 30 and 7 days before a deadline")]]),
      b, mail.err ? el("p", { "class": "mc-err" }, mail.err) : null]);
    if (had && b) b.focus({ preventScroll: true });
    if (!d || !d.enabled || !d.reason || !d.lost_count) return;
    var rows = (d.lost || []).reduce(function (a, x) { return a.concat((x.items || []).map(function (i) { return [x.day, i]; })); }, []), bounce = d.reason === "bounce";
    lost.className = "mc-sec";
    add(lost, [el("h2", null, bounce ? T("알림 메일 반송", "Email alerts bounced") : T("알림 메일 발송 실패", "Email alerts not delivered")),
      el("div", { "class": "mc-warn" }, el("b", null, bounce ? T(d.lost_since + "부터 알림 메일 " + N(d.lost_count) + "건 반송", cnt(d.lost_count, "alert") + " bounced since " + d.lost_since)
        : T(d.lost_since + "부터 알림 메일 " + N(d.lost_count) + "건 발송 실패, 수신 거부 주소", cnt(d.lost_count, "alert") + " not delivered since " + d.lost_since + ": unsubscribed address")),
        d.last_ok ? el("span", null, T("마지막 발송 ", "Last delivered ") + d.last_ok) : null),
      rows.length ? [el("h4", { "class": "mc-lost-h" }, T("미수신 알림", "Undelivered alerts")), el("ul", { "class": "mc-hist" }, rows.slice(0, 10).map(function (r) {
        var i = r[1], has = state && state.signals.filter(function (s) { return s.id === i.signal; })[0], name = EN && has ? ttl(has) : tx(i, "title") || T("삭제된 규제 정보", "Removed item");
        return el("li", null, el("time", { datetime: r[0] }, r[0]), el("div", null, has ? link("mc-p", "signal", i.signal, name, "lost|" + r[0] + i.signal + i.kind) : ko("span", "", name), has ? koTitle(has) : null, el("small", null, LOST[i.kind] || "")));
      })), rows.length > 10 ? el("p", { "class": "mc-m" }, T("외 " + N(rows.length - 10) + "건", N(rows.length - 10) + " more")) : null] : null]);
  }
  // 메일의 '알림 메일 끄기'는 #alerts 로 온다.
  function jump() {
    if (location.hash !== "#alerts" || jumped || !view.contains(bell)) return;
    jumped = true; bell.scrollIntoView(); bell.querySelector("h2").focus({ preventScroll: true });
  }

  // ── 회사 등록 ─────────────────────────────────────────────
  // 이름을 치고 '등록' 한 번이면 끝난다. 알림 메일은 회원이 고른 때만 켠다(처리방침: 수신에 동의한 경우에만 보낸다).
  // 등록 단추 바로 위의 칸 — 처음엔 고르지 않은 상태, 고르지 않아도 등록된다. 고르지 않은 회원은 첫 화면 아래 '메일로 받기'로 나중에 켠다.
  // 회사를 바꿀 때·브라우저 저장일 때·이미 켠 회원에게는 칸을 두지 않는다. 켜지 못해도 등록은 남는다(알림 메일 칸에 알린다).
  function optIn(id) {
    if (D.local() || (mail.d && mail.d.enabled)) return null;
    var box = el("input", { type: "checkbox", id: id });
    return { box: box, row: el("p", { "class": "mc-opt" }, box, el("label", { "for": id }, T("신규 규제 정보·기한 알림 메일 수신", "Receive email alerts for new regulatory items and deadlines"))) };
  }
  function mailOn(want) {
    if (!want || !want.box.checked || D.local() || (mail.d && mail.d.enabled)) return;
    setMail(true).catch(function () { /* 알림 메일 칸에 이미 알렸다 */ });
  }
  // 로그인 전에 친 회사 이름 — 이 탭의 sessionStorage 에만 30분 두고, 로그인 뒤 한 번 읽으면 지운다. 주소와 서버에는 남기지 않는다.
  var ASK = "grm-mc-ask";
  function ask(q) {
    try {
      if (q) { sessionStorage.setItem(ASK, JSON.stringify({ q: q, at: Date.now() })); return ""; }
      var v = JSON.parse(sessionStorage.getItem(ASK) || "null");
      sessionStorage.removeItem(ASK);
      return v && Date.now() - v.at < 18e5 ? String(v.q || "").slice(0, 80) : "";
    } catch (e) { return ""; }
  }
  function sign(mode) { return function () { if (window.GRM_AUTH && window.GRM_AUTH.open) window.GRM_AUTH.open(mode ? { mode: mode } : undefined); }; }
  // 등록하면 보게 되는 것의 예시. 회사·품목은 가상이고 고시 제목과 날짜만 실제 것이다(member_intro.py 와 같은 줄).
  function example() {
    var rows = [[KIND.own, "예시현탁액 회수", "Recall", T("함량 부적합", "예시현탁액"), "2026-12-18"],
      [KIND.own, "수탁사 예시수탁제약 정제 제조업무정지", "Contract manufacturer 예시수탁제약: manufacturing suspended (tablets)", T("위탁제조 품목 3개", "3 products made by this contract manufacturer"), "2027-01-11"],
      [KIND.term, "완제의약품 GMP 적합판정서 유효기간 만료", "GMP certificate expiry, finished products", T("예시제약 1공장", "Site: 예시제약 1공장"), "2027-02-26"],
      [KIND.term, "재심사기간 만료", "Re-examination period ends", "예시겔", "2027-06-14"],
      [KIND.cases, "회수 4건, 업체 3곳", "4 recalls, 3 companies", T("동일 성분·제형, 최근 12개월", "Same active ingredients and form, past 12 months"), "2026-11-27"],
      [KIND.regs, "「의약품 병용금기 성분 등의 지정에 관한 규정」 일부개정고시", "Ingredient-specific cautions", T("예시정 5밀리그램", "「의약품 병용금기 성분 등의 지정에 관한 규정」 일부개정고시"), "2026-12-15"]];
    return el("section", { "class": "mc-r-ex" }, el("header", null, el("h2", null, T("등록 후 조회 항목", "Shown after registration")), el("span", null, T("예시", "Example"))),
      el("ul", null, rows.map(function (r) { return el("li", null, el("span", null, r[0]), el("div", null, el("b", null, kor(T(r[1], r[2]))), el("small", null, kor(r[3]))), el("time", { datetime: r[4] }, r[4])); })));
  }
  // 회사에 있는 것을 센 글 — 허가 품목이 없으면 회수·처분, 그것도 없으면 적합판정서나 수탁제조. '0개'는 적지 않는다.
  // 허가 품목이 없는 제조사 — 적합판정서로 아는 것만 적는다. 오른쪽 칸(holds)에 이미 적힌 것은 되풀이하지 않는다.
  function makes(c) {
    if (c.country || c.active || c.total || !c.certs) return null;
    var t = T("GMP 적합판정서 " + N(c.certs) + "건", cnt(c.certs, "GMP certificate"));
    return [(c.cert_kinds || []).indexOf("원료의약품") >= 0 ? T("원료의약품 제조사", "API manufacturer") : "", holds(c) === t ? "" : t].filter(Boolean).join(", ") || null;
  }
  function holds(c) {
    if (c.country) return c.n_permits + c.n_other ? T((c.n_other ? "품목 " : "허가 품목 ") + N(c.n_permits + c.n_other) + "개", cnt(c.n_permits + c.n_other, c.n_other ? "product" : "licensed product")) : c.n_discontinued ? STATUS.discontinued + " " + N(c.n_discontinued) + T("개", "") : c.n_tentative ? STATUS.tentative + " " + N(c.n_tentative) + T("개", "") : "";
    var act = c.active == null ? c.total : c.active;   // 첫 화면과 같은 수(정상 허가). 모를 때만 전체 수
    if (act) return T("허가 품목 " + N(act) + "개", cnt(act, "licensed product"));
    if (c.quasi_on && c.quasi) return T("의약외품 " + N(c.quasi) + "개", cnt(c.quasi, "quasi-drug"));   // 253
    var l = [c.recalls ? T("회수 " + N(c.recalls) + "건", cnt(c.recalls, "recall")) : "", c.actions ? T("처분 " + N(c.actions) + "건", cnt(c.actions, "action")) : ""].filter(Boolean);
    if (!l.length && c.certs) l = [T("GMP 적합판정서 " + N(c.certs) + "건", cnt(c.certs, "GMP certificate"))];
    if (!l.length && c.consigned) l = [T("국내 품목 " + N(c.consigned) + "개 수탁제조", "Makes " + cnt(c.consigned, "Korean product"))];
    return l.join(", ") || (c.permits === false ? NOLIC : T("허가 품목 없음", "No licensed products"));
  }
  // 로그인 전과 등록 전, 회사 바꾸기가 한 화면이다. 이름 검색 → 선택 → 확인 → 등록.
  function register() {
    var mine = turn, seq = 0, busy = false, out = el("div", { "class": "mc-r-out" }), err = el("p", { "class": "mc-err", role: "alert" });
    var input = el("input", { id: "mc-co", type: "search", autocomplete: "off", spellcheck: "false", maxlength: "80", placeholder: T("회사명 또는 이전 상호", "Current or former name") });
    var form = el("form", { role: "search", on: { submit: function (e) { e.preventDefault(); find(); } } },
      el("label", { "for": "mc-co" }, D.foreign() ? T("회사명", "Company name") : T("회사명", "Company name in Korean")), el("div", { "class": "mc-r-in" }, input, el("button", { type: "submit" }, T("검색", "Search"))), base(baseText()));
    var sample = company ? null : example();
    function fresh1(nodes) { out.textContent = ""; add(out, nodes); }
    function find() {
      var n = ++seq, q = input.value.trim();
      err.textContent = "";
      if (q.length < 2) { fresh1(null); err.textContent = T("두 글자 이상 입력", "Enter at least 2 characters"); input.focus(); return; }
      if (!user) {
        ask(q);
        live.textContent = T("검색 결과는 로그인 후 표시", "Sign in to see results");
        fresh1(el("section", { "class": "mc-r-lg" }, el("h2", null, live.textContent),
          el("div", null, button("mc-btn mc-pri", T("무료 회원가입", "Sign up free"), sign("signup")), button("mc-btn", T("로그인", "Sign in"), sign()))));
        return;
      }
      live.textContent = T("검색 중", "Searching");
      fresh1(el("p", { "class": "mc-m mc-r-w" }, live.textContent));
      D.searchCompanies(q).then(function (rows) {
        if (n !== seq || mine !== turn) return;
        if (sample) sample.hidden = true;
        var seen = function (list) {
          live.textContent = list.length ? T("후보 " + list.length + "곳", list.length + (list.length === 1 ? " match" : " matches")) : T("검색 결과 없음", "No results");
          if (!list.length) {
            fresh1(el("div", { "class": "mc-r-no" }, el("p", null, el("b", null, live.textContent)), el("p", null, T("이전 상호 또는 회사명 일부로 재검색", D.foreign() ? "Search by a former name or part of the name" : "Search by a former name or part of the name in Korean"))));
            return;
          }
          if (list.length === 1 && !(company && company.id === list[0].id)) { check(list[0], null); return; }
          listed(list);
        };
        if (!D.foreign()) { seen(rows); return; }
        // 해외 허가 회사(249) — 후보가 여럿이면 국내 줄을 먼저 보이고 답이 오면 덧붙인다. 실패하면 국내 줄만 남는다.
        if (rows.length > 1) seen(rows);
        D.searchForeign(q).catch(function () { return []; }).then(function (more) {
          if (n !== seq || mine !== turn || form.hidden) return;
          var alone = more.filter(function (f) {
            var c = rows.filter(function (x) { return f.entp_keys.indexOf(x.id) >= 0; })[0];
            if (c) (c.far = c.far || []).push(f.name + " (" + LAND[f.country] + ")");   // 국내 회사에 이어진 해외 회사는 그 줄 안에 적는다
            return !c;
          });
          if (rows.length > 1 && !more.length) return;
          var a = document.activeElement, k = a && out.contains(a) ? a.getAttribute("data-k") : "";
          seen(rows.concat(alone));
          if (k) [].forEach.call(out.querySelectorAll("[data-k]"), function (b) { if (b.getAttribute("data-k") === k) b.focus({ preventScroll: true }); });
        });
      }).catch(function () {
        if (n !== seq || mine !== turn) return;
        live.textContent = T("검색 실패", "Search failed");
        fresh1(el("div", { "class": "mc-r-no" }, el("p", null, el("b", null, live.textContent)), button("mc-ok", T("재시도", "Retry"), find)));
      });
    }
    function listed(rows) {
      fresh1(el("ul", { "class": "mc-r-li" }, rows.map(function (c) {
        var now = company && company.id === c.id, former = c.former || [];
        // 쉼표만 다음 줄에 남지 않게 이름 끝 두 글자와 묶는다.
        var sub = c.reps.slice(0, 2).map(function (p, i, l) { return i < l.length - 1 ? [p.name.slice(0, -2), el("span", { "class": "mc-nb" }, p.name.slice(-2) + ","), " "] : p.name; });
        var b = button("mc-ok", now ? T("등록됨", "Added") : T("선택", "Select"), function () { check(c, rows); }, "co|" + c.id, cname(c) + " " + (now ? T("등록됨", "added") : T("선택", "select")));
        b.disabled = !!now;
        return el("li", null, el("div", null, D.foreign() ? land(c.country || "KR") : null, ko("b", "", cname(c)), EN && c.name_en && c.name_en !== cname(c) ? el("small", null, c.name_en) : null,
          c.far ? el("small", null, T("해외 허가권자 ", "Licence holder abroad: ") + c.far.join(", ")) : null, former.length ? el("small", null, T("이전 상호 ", "Formerly "), ko("span", "", former.map(function (f) { return cname({ name: f }); }).join(", "))) : null,
          makes(c) ? el("small", null, makes(c)) : null, sub.length ? el("small", { lang: EN && !c.country ? "ko" : null }, sub) : null), el("span", { "class": "mc-r-n" }, holds(c)), b);
      })));
    }
    // 고른 회사를 한 번 보이고 등록한다. 알림 메일 칸은 등록 단추 바로 위에 있다.
    function check(c, rows) {
      var act = c.country ? c.n_permits + c.n_other : c.active == null ? c.total : c.active, former = c.former || [], want = company ? null : optIn("mc-opt-reg"), h = el("h2", { tabindex: "-1" }, ko("span", "", cname(c)));
      var b = button("mc-btn mc-pri", T("등록", "Add"), function () { pick(c, b, want); });
      form.hidden = true; if (sample) sample.hidden = true; err.textContent = "";
      fresh1(el("section", { "class": "mc-r-ok" }, h, facts([[T("영문 회사명", "Company name in English"), EN && c.name_en !== cname(c) && c.name_en], [T("허가 국가", "Licensed in"), c.country ? LAND[c.country] : ""],
        [c.country && c.n_other ? T("품목", "Products") : act || c.country ? T("허가 품목", "Licensed products") : T("공개 자료", "On record"), el("strong", null, act ? T(N(act) + "개", N(act)) : holds(c))], [T("제조", "Manufacturing"), makes(c)],
        [T("대표 품목", "Products include"), c.reps.slice(0, 2).map(function (r) { return r.name; }).join(", ")],
        [T("이전 상호", "Formerly"), former.map(function (f) { return cname({ name: f }); }).join(", ")], [T("해외 허가권자", "Licence holder abroad"), (c.far || []).join(", ")]]),
        want ? want.row : null, el("div", { "class": "mc-r-go" }, b, button("mc-lnk", T("재검색", "Search again"), function () {
          if (busy) return;
          form.hidden = false; err.textContent = ""; if (rows) listed(rows); else fresh1(null); if (sample) sample.hidden = !!rows; input.focus(); input.select();
        }))));
      h.focus({ preventScroll: true });
    }
    function pick(c, b, want) {
      if (busy) return;
      var who = user, first = !company;
      busy = true; b.setAttribute("aria-busy", "true"); b.textContent = T("저장 중", "Saving"); err.textContent = "";
      D.register(c.id).then(function (r) {
        if (who !== user) return;
        company = r.company; reg = "ok"; filter = blankFilter(); added = cname(company);
        if (first) mailOn(want);
        if (mine === turn) go("signals");
      }).catch(function () {
        busy = false; b.removeAttribute("aria-busy"); b.textContent = T("등록", "Add");
        err.textContent = T("등록 실패. 재시도", "Could not add the company. Retry");
      });
    }
    var off = null;
    if (company) {
      off = button("mc-lnk", T("등록 해제", "Remove"), function () {
        if (!off.dataset.sure) { off.dataset.sure = "1"; off.textContent = D.local() ? T(cname(company) + " 등록 해제", "Remove " + cname(company)) : T(cname(company) + " 등록과 알림 메일 설정 해제", "Remove " + cname(company) + " and email alert settings"); return; }
        off.disabled = true;
        D.unregister().then(function () { company = null; state = null; mark(""); loadMail(); if (mine === turn) go("signals"); })
          .catch(function () { off.disabled = false; delete off.dataset.sure; off.textContent = T("해제 실패. 재시도", "Could not remove. Retry"); });
      });
    }
    put(el("div", { "class": "mc-rg" }, h1(company ? T("등록 회사 변경", "Change registered company") : T("회사 등록", "Add a company")),
      el("p", { "class": "mc-r-m" }, !user ? [el("span", null, T("회원 무료", "Free for members")), button("mc-lnk", T("로그인", "Sign in"), sign())]
        : D.local() ? el("span", null, T("이 브라우저에만 저장", "Saved in this browser only")) : priv()),
      !user ? null : company ? staleBox() : moveBox(mine),
      form, out, err, sample, off ? el("div", { "class": "mc-end" }, off) : null,
      company ? null : el("nav", { "class": "mc-r-ft", "aria-label": T("마이페이지", "My page") }, link("", "saved", null, T("저장한 항목", "Saved items")), link("", "firms", null, TABS[2][1]), link("", "quiz", null, TABS[4][1]))));
    var q = user && !company ? ask() : "";
    if (q) { input.value = q; find(); }
  }
  // 계정에 이미 회사가 있는데 이 브라우저 칸에 다른 회사가 남았다 — 옮기지 않고 지우기만 보인다.
  function staleBox() {
    var p = D.pending();
    if (!p || (company && p.id === company.id)) return null;
    var err = el("p", { "class": "mc-err", role: "alert" }), who = user, b;
    b = button("mc-lnk", T("삭제", "Delete"), function () {
      b.disabled = true; err.textContent = "";
      D.dropLocal().then(function () { if (who === user) redraw(); }, function () {
        if (who !== user) return;
        b.disabled = false; err.textContent = T("삭제 실패", "Could not delete");
      });
    }, "stale", T(cname(p) + " 삭제", "Delete " + cname(p)));
    return el("section", { "class": "mc-sec mc-move" }, el("p", null, T("이 브라우저에 저장한 회사: ", "Company saved in this browser: "), ko("b", "", cname(p)), " ", b), err);
  }
  // 이 브라우저에만 저장했던 회사 — 회원이 누를 때만 계정으로 옮기거나 지운다. 누르지 않으면 그대로 둔다.
  function moveBox(mine) {
    var p = D.pending();
    if (!p) return null;
    var err = el("p", { "class": "mc-err", role: "alert" }), busy = false, who = user, b1, b2, want = optIn("mc-opt-mv");
    function run(fn, ok, fail) {
      if (busy) return;
      busy = true; b1.disabled = b2.disabled = true; err.textContent = "";
      fn().then(function (r) { if (who !== user) return; ok(r); }, function () {
        if (who !== user) return;
        busy = false; b1.disabled = b2.disabled = false; err.textContent = fail;
      });
    }
    b1 = button("mc-ok", T("계정에 저장", "Save to my account"), function () {
      run(D.moveLocal, function (r) { company = r.company; reg = "ok"; filter = blankFilter(); added = cname(company); mailOn(want); if (mine === turn) go("signals"); },
        T("계정 저장 실패. 아래에서 회사 검색 후 등록", "Could not save to your account. Search for the company below and add it"));
    });
    b2 = button("mc-lnk", T("저장 없이 삭제", "Delete without saving"), function () {
      run(D.dropLocal, function () { if (mine === turn) show(); }, T("삭제 실패", "Could not delete"));
    });
    return el("section", { "class": "mc-sec mc-move" }, el("h2", null, T("이 브라우저에 저장한 회사", "Company saved in this browser")),
      el("p", null, ko("b", "", cname(p))), want ? want.row : null, el("div", { "class": "mc-mvb" }, b1, b2), err);
  }
  function search(id, label, input) { return el("div", { "class": "mc-find" }, el("label", { "for": id }, label), el("div", { "class": "mc-inp" }, input, ic("search")), base(state && lands().length ? PBASE : "")); }
  // 받는 허가 자료의 범위. 검색 결과가 없을 때도 그대로 보인다.
  var NOLIC = T("완제의약품 허가 없음", "No finished drug product licences");
  var BASE = T("품목은 완제의약품 허가 기준. 한약제제·의약외품·원료의약품 제외", "Products: finished drug product licences. Herbal medicines, quasi-drugs and APIs excluded");
  var PBASE = T("품목은 한국 완제의약품 허가, 미국 FDA 허가·등록, EU 중앙허가 기준. 한약제제·의약외품·원료의약품 제외", "Products: finished drug product licences in Korea, FDA-approved and FDA-listed in the US, centrally authorised in the EU. Herbal medicines, quasi-drugs and APIs excluded");
  function baseText() { return D.foreign() ? T("회사는 한국 완제의약품 허가·GMP 적합판정서·수탁제조, 미국 FDA 허가·등록, EU 중앙허가 기준", "Companies: finished drug product licences, GMP certificates and contract manufacturing in Korea, FDA-approved and FDA-listed products in the US, centrally authorised products in the EU") : T("회사는 완제의약품 허가·GMP 적합판정서·수탁제조 기준", "Companies: finished drug product licences, GMP certificates and contract manufacturing"); }
  var QBASE = T("품목은 완제의약품·의약외품 허가 기준. 한약제제·원료의약품 제외", "Products: finished drug product and quasi-drug licences. Herbal medicines and APIs excluded");
  var QPBASE = T("품목은 한국 완제의약품·의약외품 허가, 미국 FDA 허가·등록, EU 중앙허가 기준. 한약제제·원료의약품 제외", "Products: finished drug product and quasi-drug licences in Korea, FDA-approved and FDA-listed in the US, centrally authorised in the EU. Herbal medicines and APIs excluded");
  function base(text) { var q = state && state.quasi_on; return el("p", { "class": "mc-base" }, text === PBASE && q ? QPBASE : text || (q ? QBASE : BASE)); }
  // 253 개수 — 의약외품 자료가 들어온 뒤에만 '의약품 N개 · 의약외품 M개'(0 은 빼고, 더한 수는 적지 않는다). 그 전에는 지금 문구
  // 둘 다 0(의약품이 모두 취하·만료이고 정상 의약외품도 없다)이면 숫자 없이 '허가 품목'
  function counts(drug, quasi, on) {
    var parts = D.countParts(drug, quasi, on);
    if (!parts.length) return T("허가 품목", "Licensed products");
    return parts.map(function (x) {
      return x[0] === "product" ? T("허가 품목 " + N(x[1]) + "개", cnt(x[1], "product") + " licensed in Korea")
        : x[0] === "drug" ? T("의약품 " + N(x[1]) + "개", cnt(x[1], "medicine")) : T("의약외품 " + N(x[1]) + "개", cnt(x[1], "quasi-drug"));
    }).join(" · ");
  }
  function facts(rows) {
    return el("dl", { "class": "mc-dl" }, rows.filter(function (r) { return r && r[1]; }).map(function (r) {
      return el("div", null, el("dt", null, r[0]), r[1].nodeType ? el("dd", null, r[1]) : ko("dd", "", r[1]));
    }));
  }
  // 표 — 좁은 화면에서는 한 줄씩 풀리고 칸 이름이 앞에 붙는다. 빈 칸은 그때 보이지 않는다.
  function table(heads, rows, cls, short) {
    return el("div", { "class": "mc-tbw" }, el("table", { "class": "mc-tb" + (cls ? " " + cls : ""), role: "table" },
      el("thead", { role: "rowgroup" }, el("tr", { role: "row" }, heads.map(function (h) { return el("th", { role: "columnheader", scope: "col" }, h); }))),
      el("tbody", { role: "rowgroup" }, rows.map(function (r) { return el("tr", { role: "row" }, r.map(function (c, i) { return el("td", { role: "cell", "data-l": i ? (short && short[i]) || heads[i] : null }, c ? el("span", null, c) : null); })); }))));
  }
  function sec(title, body) { return body ? el("section", { "class": "mc-sec" }, el("h2", null, title), body) : null; }

  // ── 시그널 첫 화면 ────────────────────────────────────────
  // 영문이 없어 국문 그대로 나가는 제목과 사유에는 영문 화면에서 국문임을 밝힌다
  function kor(s) { return EN && /[가-힣]/.test(s) ? ko("span", null, s) : s; }
  // 처분 내용이나 품목 수십 개가 통째로 든 제목은 세 줄까지만 보인다. 글자는 그대로 두고, 전문은 근거에 있다.
  function name3(g, s) { return clip(s || ttl(g)); }
  function clip(s) { return s.length > 120 ? el("span", { "class": "mc-t3", lang: EN && /[가-힣]/.test(s) ? "ko" : null }, s) : kor(s); }
  // 회사 단위 처분은 처분 이름만 제목으로, 기간은 따로 적는다. 원문 제목은 근거에 그대로 있다.
  function ttl(g) { return EN && g.title_en || (under(g) ? g.kind_en : raw(g)); }
  function raw(g) { return g.brief ? g.brief.name : D.headline(g); }
  // 영문 제목이 없으면 영문 종류 이름이 제목이고 국문 원제목은 그 아래 줄이다. 지어서 옮기지 않는다(알림 메일도 같다).
  function under(g) { return EN && !g.title_en && !!g.kind_en; }
  function koTitle(g) { return under(g) ? el("small", { "class": "mc-ko" }, clip(raw(g))) : null; }
  function term2(g) { return !g.brief ? null : el("span", { "class": "mc-num" }, el("time", { datetime: g.brief.from }, g.brief.from), " ~ ", el("time", { datetime: g.brief.to }, g.brief.to)); }
  function newest(a, b) { return (a.published || "") < (b.published || "") ? 1 : -1; }
  function every(g) { return g.plan.tracks.reduce(function (l, t) { return l.concat(t.stages.map(function (x) { return { t: t, x: x }; })); }, []); }
  function lastDue(g) { return every(g).map(function (r) { return r.x.due || ""; }).sort().pop() || ""; }
  function sortOf(x) { return x.fda ? "fda" : x.kind_code === "limit" ? "limit" : x.ref ? "cases" : x.own ? "own" : x.stages ? "term" : "regs"; }
  // 만료·취하 제품에만 걸린 것은 rest 로 뺀다. 회수·처분은 그래도 앞에 둔다.
  function kindOf(x) { return !x.hits.length && !x.own && !x.cert && !x.sites ? "rest" : sortOf(x); }
  var KIND = { own: T("회수·처분", "Recalls and administrative actions"), term: T("기한", "Deadline"), regs: T("고시·가이드라인", "Notices and guidelines"), cases: T("동일 성분 회수", "Recalls of same-ingredient products"), limit: T("EMA·MHRA", "EMA and MHRA"), fda: T("FDA 483·경고서한·수입경보", "FDA 483s, warning letters and import alerts") };
  function groups(s) {
    var g = { own: [], fda: [], term: [], regs: [], cases: [], limit: [], rest: [] };
    s.signals.forEach(function (x) {
      var k = kindOf(x);
      g[k].push(x);
    });
    [g.own, g.fda, g.cases, g.limit, g.rest].forEach(function (l) { l.sort(newest); });
    g.regs.sort(D.byRule);
    // 다가오는 기한이 이른 순, 날짜가 모두 지난 공고는 그 뒤에 최근 것부터
    g.term.sort(function (a, b) {
      var x = a.plan.next_due, y = b.plan.next_due;
      return x && y ? (x < y ? -1 : x > y ? 1 : 0) : x ? -1 : y ? 1 : lastDue(a) < lastDue(b) ? 1 : -1;
    });
    return g;
  }
  // 조회에 실패해 결과가 빠졌을 수 있을 때만 맨 위에 알린다. 정보가 원래 없는 것과 등록 예정은 급한 일이 아니라 조회 범위(notes)에 적는다.
  function gaps(only) {
    var out = [], line = function (a, b) { out.push(el("li", null, el("b", null, a), b ? el("span", null, b) : null)); };
    state.sources.forEach(function (s) {
      if (s.again) out.push(partLine({ key: "fda", name: s.name, name_en: s.name_en, at: "fail" }));
      else if (s.stale) line(tx(s, "name") + T(" 조회 실패", " not loaded"), s.ok_at ? T("마지막 조회 ", "Last checked ") + stamp(s.ok_at) : "");
    });
    if (!state.sources.length) line(T("규제 정보 조회 실패", "Regulatory items not loaded"));
    if (!only) ["own", "fda", "term", "regs", "cases", "limit"].forEach(function (k) {
      if (state.lost[k]) line(T(KIND[k] + " " + N(state.lost[k]) + "건 조회 실패", KIND[k] + ": " + cnt(state.lost[k], "item") + " not loaded"));
    });
    if (!only && state.products.length < state.total) line(T("전체 " + N(state.total) + "개 중 " + N(state.products.length) + "개만 조회됨", "Only " + N(state.products.length) + " of " + N(state.total) + " products loaded"));
    if (!only && state.quasi_got < state.quasi_total) line(T("의약외품 전체 " + N(state.quasi_total) + "개 중 " + N(state.quasi_got) + "개만 조회됨", "Only " + N(state.quasi_got) + " of " + N(state.quasi_total) + " quasi-drugs loaded"));
    if (!only && state.dmf_got < state.dmf_total) line(T("등록한 원료(DMF) 전체 " + N(state.dmf_total) + "건 중 " + N(state.dmf_got) + "건만 조회됨", "Only " + N(state.dmf_got) + " of " + N(state.dmf_total) + " DMF registrations loaded"));
    if (!only) out = missing().map(partLine).concat(out);
    return out.length ? el("ul", { "class": "mc-warn" }, out) : null;
  }
  // 해외 자료와 제조소 — 받지 못했거나 아직 받는 중인 것. '없음'과 가르려고 늘 이름을 적는다.
  var PARTAT = { wait: T(" 조회 중", " loading"), fail: T(" 조회 실패", " not loaded"), done: T(" 조회 완료", " loaded"), "new": T(" 조회 완료", " loaded") };
  function missing() { return state.missing || []; }
  // 단추 자리는 조회 중일 때부터 비워 둔다 — 글이 바뀌어도 줄 높이가 같아 보던 자리가 밀리지 않는다.
  function partLine(x) {
    var fail = x.at === "fail", b = button("mc-lnk", fail ? T("재조회", "Reload") : T("표시", "View"), function () { if (fail) D.again(); show(true); }, "part|" + x.key, tx(x, "name") + ", " + (fail ? T("재조회", "reload") : T("표시", "view")));
    if (!fail && x.at !== "new") b.style.visibility = "hidden";
    return el("li", { "class": "mc-part", "data-part": x.key }, el("b", null, tx(x, "name") + PARTAT[x.at]), b);
  }
  // 늦게 온 자료 — 그 줄의 글만 바꾸고 나머지 화면은 두었다가, '보기'를 누르거나 화면을 옮기면 더한다.
  function cameLate() {
    var olds = [].slice.call(view.querySelectorAll("[data-part]")), cov = document.getElementById("mc-cov");
    missing().forEach(function (x, i) { if (!olds[i]) return;
      var li = partLine(x); li.style.minHeight = olds[i].offsetHeight + "px";   // 글이 짧아져 줄 수가 줄어도 아래가 올라오지 않게
      olds[i].parentNode.replaceChild(li, olds[i]);
    });
    if (cov) { var c = coverage(); if (c) cov.parentNode.replaceChild(c, cov); }
    if (olds.length) live.textContent = missing().map(function (x) { return tx(x, "name") + PARTAT[x.at]; }).join(", ");
  }
  // 조회는 됐지만 원래 없거나 아직 올리지 않은 것 — [글, 단추]. g 는 한 건 화면.
  function notes(g) {
    var out = [], blank = g ? g.blank.length : state.blank;
    if (!g && state.held) out.push([T("회수·처분 " + N(state.held) + "건 등록 예정", N(state.held) + (state.held === 1 ? " recall or action" : " recalls or actions") + " to be added")]);
    if (!g && state.held_visits) out.push([T("GMP 실사 " + N(state.held_visits) + "건 등록 예정", cnt(state.held_visits, "inspection") + " to be added")]);
    if (g && g.unlinked) out.push([T("품목 미확인 공고 대상 " + N(g.unlinked) + "개", cnt(g.unlinked, "listed item") + " not matched")]);
    if (blank) out.push([T("첨가제 정보 없는 품목 " + N(blank) + "개", cnt(blank, "product") + " with no excipient data"),
      button("mc-lnk", T("품목 조회", "View"), function () { filter = blankFilter(); filter.q = NOEX; go("products"); })]);
    return out;
  }
  function noteList(g) { var l = notes(g); return l.length ? el("ul", { "class": "mc-note" }, l.map(function (x) { return el("li", null, x[0], x[1]); })) : null; }
  var added = "", told1 = "";   // 방금 등록한 회사 이름 — 다음 화면 한 번만 보인다
  function priv() { return el("span", { "class": "mc-priv" }, ic("lock"), T("본인만 조회 가능", "Visible only to you")); }
  // 나라별 수. 0 은 적지 않고, 판매 중단이나 잠정승인만 있으면 그 수를 적는다. 허가번호 없는 미국 품목(OTC 기준 등)이 섞이면 '허가 품목'이라 하지 않는다.
  function landText(act) {
    var on = (state.total && act ? ["KR"] : []).concat(lands().filter(function (k) { return listed(k).length; }));
    if (on.length) return (listed("US").some(function (p) { return !p.permit_no; }) ? T("품목 ", "Products: ") : T("허가 품목 ", "Licensed products: ")) + on.map(function (k) { return LAND[k] + " " + N(k === "KR" ? act : listed(k).length) + T("개", ""); }).join(", ");
    return ["discontinued", "tentative"].map(function (s) { var n = farAll().filter(function (p) { return p.status === s; }).length; return n ? LAND.US + " " + STATUS[s] + " " + N(n) + T("개", "") : ""; }).filter(Boolean).join(", ");
  }
  function actText(n) { return T("허가 품목 " + N(n) + "개", cnt(n, "product") + " licensed in Korea"); }
  function head(on) {
    var act = state.products.filter(function (p) { return p.status === "active"; }).length, far = lands().length;
    // 0 은 적지 않는다. 셀 것이 원 포장 표시 없는 라벨뿐이면 그 수를 그 이름으로 적는다.
    var bareUs = farAll().filter(function (p) { return p.country === "US" && p.unmarked; }).length;
    var qact = typeof state.quasi_active === "number" ? state.quasi_active : (state.quasi || []).filter(function (p) { return p.status === "active"; }).length, qon = state.quasi_on && qact > 0;
    var t = far && landText(act) ? landText(act) + (qon ? " · " + counts(0, qact, true) : "") : (qon ? counts(act, qact, true) : act ? actText(act) : bareUs ? T("미국 라벨 품목 " + N(bareUs) + "개", "US labels: " + N(bareUs)) : T("허가 품목", "Licensed products"));
    return [el("header", { "class": "mc-top" }, el("div", null, ko("h1", null, cname(company)),
      el("p", { "class": "mc-meta" }, !state.total && !far && !qon ? maker() ? el("span", null, makerName()) : null : on === "products" || tabless() ? el("span", null, t) : link("mc-lnk", "products", null, t),
        !state.checked ? null : el("span", { "class": "mc-num" }, T("", "Checked ") + stamp(state.checked) + T(" 조회", "")),
        on === "products" && hasMade() ? button("mc-lnk", MADE, function () { var h = document.getElementById("mc-made"); if (h) { h.tabIndex = -1; h.scrollIntoView(); h.focus({ preventScroll: true }); } }) : null,
        link("mc-lnk", "register", null, T("등록 회사 변경", "Change registered company")), priv()))), on === "home" && told1 ? el("p", { "class": "mc-added", role: "status" }, ic("check"), el("span", null, ko("b", "", told1), T(" 등록됨", " added"))) : null, gaps()];
  }
  function fold(k, title, sub, body, cls) {
    var d = el("details", { "class": "mc-fold" + (cls ? " " + cls : ""), open: !!open[k], on: { toggle: function () { open[k] = d.open; fill(); } } },
      el("summary", { "data-k": "fold|" + k }, el("span", null, title), sub ? [" ", el("span", { "class": "mc-m mc-num" }, sub)] : null, ic("chevron-down")));
    function fill() { if (d.open && typeof body === "function") { add(d, body()); body = null; } }   // 긴 목록은 열 때 그린다
    if (typeof body !== "function") add(d, body); else fill();
    return d;
  }
  function cards(list) { return el("div", { "class": "mc-list" }, list.map(card)); }
  // 제품이 없는 회사에는 제품 이야기를 하지 않는다
  function ownT() { return state.total ? T("회사와 허가 품목의 회수·처분", "Recalls and actions on this company") : T("회사의 회수·처분", "Recalls and actions on this company"); }
  // 종류 이름과 차례. 숫자는 보이는 줄(묶음) 수다.
  var SORTS = [["own", KIND.own], ["visit", T("GMP 실사", "GMP inspections")], ["fda", KIND.fda], ["term", T("기한", "Deadlines")], ["regs", KIND.regs], ["cases", KIND.cases], ["limit", KIND.limit]];
  function sortName(k) { return SORTS.filter(function (x) { return x[0] === k; })[0][1]; }
  function sets(g) {
    var out = {};
    SORTS.forEach(function (x) {
      var k = x[0];
      out[k] = D.bundle(k === "own" ? g.own.filter(function (y) { return !y.visit; }) : k === "visit" ? g.own.filter(function (y) { return y.visit; }) : g[k]);
      out[k].forEach(function (b) { b.sort = k; });
    });
    // 245 갱신 신청 기한 중 지난 날짜와 90일 넘게 남은 날짜는 각각 한 묶음으로 접는다 — 갈래 수·칸·차례에 넣지 않는다
    var renew = function (b) { return b.g.kind_code === "renewal"; };
    var past = function (b) { return renew(b) && !b.g.plan.next_due; }, later = function (b) { return renew(b) && b.g.plan.next_due && daysTo(b.g.plan.next_due) > SOON; };
    out.renewPast = out.term.filter(past).sort(function (a, b) { return lastDue(a.g) < lastDue(b.g) ? 1 : -1; });   // 최근 날짜부터
    out.renewLater = out.term.filter(later).sort(function (a, b) { return a.g.plan.next_due < b.g.plan.next_due ? -1 : 1; });   // 가까운 날짜부터
    out.term = out.term.filter(function (b) { return !past(b) && !later(b); });
    return out;
  }
  // 전체 화면의 세 칸 — 90일 안의 기한과 처분, 최근 30일에 나온 것(회사 자신의 회수·처분·실사가 맨 위), 나머지. 한 줄은 한 칸에만 든다.
  // 참고 규제(해외 기관 권고)는 두 칸 모두에서 국내 공고와 사례 뒤에 둔다. 여러 건이 한꺼번에 나와도 앞자리를 차지하지 않는다.
  function split(all) {
    var soon = [], fresh = [], rest = [], rank = function (b) { return b.sort === "own" || b.sort === "visit" || b.sort === "fda" ? 0 : b.sort === "limit" ? 2 : 1; };
    all.forEach(function (b) {
      var w = near(b), n = b.g.published ? -daysTo(b.g.published) : 999;
      if (w && w.soon) soon.push(b); else if (n >= 0 && n <= NEW) fresh.push(b); else rest.push(b);
    });
    soon.sort(function (a, b) { return near(a).at < near(b).at ? -1 : near(a).at > near(b).at ? 1 : 0; });
    fresh.sort(function (a, b) { return rank(a) - rank(b) || newest(a.g, b.g); });
    rest.sort(function (a, b) { var x = near(a), y = near(b); return x && y ? (x.at < y.at ? -1 : x.at > y.at ? 1 : 0) : x ? -1 : y ? 1 : (a.sort === "limit") - (b.sort === "limit") || (when(a.g)[0] < when(b.g)[0] ? 1 : when(a.g)[0] > when(b.g)[0] ? -1 : 0); });
    return [["soon", T(SOON + "일 내 기한·처분", "Deadlines and actions within " + SOON + " days"), soon], ["fresh", T("최근 " + NEW + "일 신규", "New in the last " + NEW + " days"), fresh],
      ["else", soon.length || fresh.length ? T("기타", "Other") : T("규제 정보", "Regulatory items"), rest]];
  }
  // 다가오는 날짜 — 기한, 시행일, 처분 기간의 시작이나 끝. 지난 것은 null
  function near(b) {
    var g = b.g, p = g.own ? D.period(g, today()) : null, at, t;
    if (p) { if (daysTo(p.to) < 0) return null; at = daysTo(p.from) > 0 ? p.from : p.to; t = at === p.from ? T(N(daysTo(at)) + "일 후 처분 시작", "Action starts in " + cntDay(daysTo(at))) : daysTo(at) === 0 ? T("오늘 처분 종료", "Action ends today") : T(N(daysTo(at)) + "일 후 처분 종료", "Action ends in " + cntDay(daysTo(at))); }
    else { at = g.stages ? g.plan.next_due : g.due && daysTo(g.due) >= 0 ? g.due : ""; if (!at) return null; t = left(at); }
    return { at: at, text: t, soon: daysTo(at) <= SOON, hot: !p && daysTo(at) <= HOT, period: p };
  }
  // 묶음의 제품 — 겹치면 하나로. 정상 제품이 없으면 만료·취하 제품
  function together(b) {
    var seen = {}, out = [];
    b.list.forEach(function (g) { (g.hits.length ? g.hits : g.ended).forEach(function (h) { if (!seen[h.seq]) { seen[h.seq] = 1; out.push(h); } }); });
    return out;
  }
  function setTitle(b) { return !b.name ? name3(b.g) : EN && under(b.g) ? kor(b.g.kind_en) : kor(b.name); }
  function setKo(b) { return b.name && under(b.g) ? el("small", { "class": "mc-ko" }, ko("span", "", b.name)) : koTitle(b.g); }
  function times(b) {
    var n = b.list.length;
    if (b.g.cert) return T("제조소 " + N(n) + "곳", cnt(n, "site"));
    var days = b.list.map(function (g) { return g.published; }).join(", ");
    return (b.list.every(function (g) { return /개정/.test(g.title); }) ? T("개정 " + N(n) + "회: ", cnt(n, "amendment") + ": ") : T("공고 " + N(n) + "회: ", cnt(n, "notice") + ": ")) + days;
  }
  // 종류 칸 — 기관과 문서 이름(member-company-data.js 의 docKind)
  function rowKind(b) { return tx(b.g, "doc"); }
  // 목록 한 줄 — 날짜, 종류, 제목(원문 그대로 두 줄까지), 까닭 한 줄, 남은 날이나 제품 수
  function line(b) {
    var g = b.g, w = near(b), all = together(b), day = w ? w.at : when(g)[0], sub = [], n = all.length, p, why1 = null;
    if (b.many) sub.push(times(b));
    else if (g.cert) sub.push(ko("span", "", g.site || ""));
    else if (g.sites) sub.push(tx(g, "in_force_text"));
    else if (g.kind_code === "case") sub.push(caseCount(g));
    else if (g.visit) sub.push(visit(g));
    if (g.own && (p = D.period(g, today()))) sub.push(el("span", { "class": "mc-num" }, p.from + " ~ " + p.to));
    if (g.whole.length && !told(g)) sub.push(reach(g));
    if (g.abroad) sub.push(abroadSub(g));
    if (!g.abroad && !b.many && (b.sort === "own" || b.sort === "cases") && !g.visit && tx(g, "summary")) why1 = kor(tx(g, "summary"));
    if (w && n) sub.push([ko("span", "", all[0].product.name), n > 1 ? T(" 외 " + N(n - 1) + "개", " and " + N(n - 1) + " more") : null]);
    if (!b.many && g.off.length) sub.push(ko("span", "", g.off.join(", ")));
    if (!b.many && g.unplaced) sub.push(UNPLACED);
    if (!w && g.due) sub.push(when(g)[1]);
    return el("li", { "class": w && w.hot ? "mc-u" : null }, el("time", { datetime: day }, day), el("span", { "class": "mc-lk" + (b.sort === "own" ? " mc-lo" : "") }, rowKind(b)),
      el("div", { "class": "mc-lt" }, link("mc-t", "signal", b.id, setTitle(b), "open|" + b.id), setKo(b), sub.map(function (x) { return el("small", null, x); }), why1 ? el("small", { "class": "mc-l1" }, why1) : null),
      el("span", { "class": "mc-lr" }, w ? w.text : g.abroad ? abroadAt(g) : n ? T("품목 " + N(n) + "개", cnt(n, "product")) : g.sites ? siteCount(g) : ""));
  }
  function lines(list) { return el("ul", { "class": "mc-ln" }, list.map(line)); }
  // 종류를 눌러 거른다 — 주소를 바꾸되 보던 자리와 초점은 그대로 둔다. 0 은 누를 것이 없어 글자로만 보인다.
  function sorts(s, f, total) {
    var item = function (k, name, n) {
      var inner = [el("span", null, name), " ", el("b", null, N(n))], v = "signals" + (k ? "/" + k : "");
      if (!n) return el("li", null, el("span", { "class": "mc-fi" }, inner));
      var a = el("a", { "class": "mc-fi", href: "#" + v, "data-k": "f|" + k, on: { click: function (e) {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault(); if (here().f === k) return;
        history.pushState({ mc: {} }, "", "#" + v); fresh(); keep = "f|" + k; home(); live.textContent = name + " " + T(N(n) + "건", N(n));
      } } }, inner);
      if (f === k) a.setAttribute("aria-current", "true");
      return el("li", null, a);
    };
    return el("nav", { "class": "mc-f", "aria-label": T("구분", "Type") }, el("ul", null, item("", T("전체", "All"), total), SORTS.filter(function (x) {
      // 조회하지 못한 갈래는 0 으로 적지 않는다. 회수·처분만 0 도 사실로 적는다
      return s[x[0]].length || x[0] === "own" && state.covered.own && !state.held;
    }).map(function (x) { return item(x[0], x[1], s[x[0]].length); })));
  }
  function home() {
    var g = groups(state), out = [], s = sets(g), ok = state.covered, own = ownT(), all = SORTS.reduce(function (l, x) { return l.concat(s[x[0]]); }, []), f = here().f, any = all.length > 0;
    if (!f || !s[f] || !s[f].length || all.length <= FEW) f = "";
    out.push(head("home"));
    out.push(staleBox());
    drawMail(); out.push(lost);
    if (state.sites) out.push(plants());
    if (tabless()) { if ((state.quasi || []).length) out.push(quasiPart(state.quasi)); out.push(dmfSec()); }   // 253
    function part(k, title, list, draw, n) {
      if (!list.length) return;
      var few = open[k] ? list : list.slice(0, n), left = list.length - few.length, t = T(N(left) + "건 더 보기", N(left) + " more");
      out.push(sec(title, [draw(few), left ? button("mc-more", t, function () { keep = "open|" + list[n].id; open[k] = true; redraw(); }, "more|" + k, title + ", " + t) : null]));
    }
    // 몇 건뿐인 회사는 거르지도 나누지도 않고, 급한 순서로 모두 펼쳐 보인다
    if (any && all.length <= FEW) {
      var flat = split(all).reduce(function (l, x) { return l.concat(x[2]); }, []);
      out.push(sec(T("규제 정보 " + N(flat.length) + "건", cnt(flat.length, "regulatory item")), state.foreign ? lines(flat) : cards(flat.reduce(function (l, b) { return l.concat(b.list); }, []))));
    } else if (any) {
      out.push(sorts(s, f, all.length));
      if (f) part("f", T(sortName(f) + " " + N(s[f].length) + "건", sortName(f) + ": " + N(s[f].length)), s[f], lines, 40);
      else split(all).forEach(function (x) { part(x[0], x[1], x[2], lines, x[0] === "else" ? 10 : Math.min(12, x[2].filter(function (b) { return b.sort !== "limit"; }).length + REFS)); });
    }
    if (!f || f === "term") out.push(renewFold("renew-later", s.renewLater, "다가오는 갱신 신청 기한 ", "upcoming renewal deadline"), renewFold("renew-past", s.renewPast, "지난 갱신 신청 기한 ", "past renewal deadline"));
    if (!f) {
      var term = sortName("term"), regs = sortName("regs");
      var zero = [[own, ok.own, state.held], [T("지적이 공개된 GMP 실사", "GMP inspections with published observations"), ok.inspection, state.held_visits]].concat(state.total ? [[term, ok.term], [regs, ok.regs], [KIND.cases, ok.cases]] : []);
      if (company.country) zero = [];
      if (state.foreign) zero = zero.concat(fdaOn() ? [[[T("FDA 회수", "FDA recalls"), since() ? el("small", null, since()) : null], ok.us_recall], [KIND.fda, ok.us_firm]].filter(function (x, i) { return !norecord(!i); }) : []);
      // EU 회사는 조회하는 규제 자료가 없고, 미국 회사는 확인 기록이 아직 없을 수 있다. 없다고 적지 않고 품목을 보인다.
      var land = company.country, mineL = land ? listed(land).slice().sort(byName) : [];
      if (land && !zero.length) out.push(any || !mineL.length ? null : sec(T(LAND[land] + " 품목 " + N(mineL.length) + "개", LAND[land] + ": " + cnt(mineL.length, "product")), [ftable(land, mineL.slice(0, 12)), mineL.length > 12 ? link("mc-more", "products", null, T(N(mineL.length - 12) + "개 더 보기", N(mineL.length - 12) + " more")) : null]));
      // 미국 라벨에 제조소로 적혔지만 FDA 회사와 이어지지 않은 곳은 FDA 자료를 맞춰 보지 못했다. 다 본 것처럼 적지 않는다.
      else if (!any && state.sources.length) out.push(sec(state.held || state.held_visits ? T("표시할 규제 정보 없음", "No regulatory items") : zero.length && !zero.some(function (x) { return x[1]; }) ? T("규제 정보 조회 실패", "Regulatory items not loaded") : missing().length || (fdaOn() ? norecord(true) || norecord(false) : hasMade()) || !zero.every(function (x) { return x[1]; }) ? T("조회한 자료에 해당 사항 없음", "None found in the sources checked") : T("해당 사항 없음", "None found"),
        el("ul", { "class": "mc-zero" }, zero.map(function (x) { return el("li", null, x[0], x[2] ? el("span", { "class": "mc-m" }, T(N(x[2]) + "건 등록 예정", N(x[2]) + " to be added")) : x[1] ? el("b", null, "0") : el("span", { "class": "mc-m" }, T("조회 실패", "Not loaded"))); }))));
      if (!state.total) out.push(consigned());
      if (!state.total && !lands().length) out.push(madeSec(6));
      if (state.changes.length) out.push(changes());
      if (g.rest.length) out.push(fold("rest", T("만료·취하 품목의 규제 정보", "Items on expired or withdrawn products"), T(N(g.rest.length) + "건", N(g.rest.length)), cards(g.rest), "mc-seen"));
      out.push(coverage());
      if (all.length <= FEW && state.products.length) out.push(plain());
      if (!D.local()) out.push(bell);
    }
    put(out);
  }
  // 245 갱신 신청 기한 묶음(90일 넘게 남은 것, 지난 것) — 접어서 한 줄(열면 날짜마다 한 줄과 품목 수)
  function renewFold(k, l, ko, en) {
    l = l || [];
    var n = l.reduce(function (c, b) { return c + together(b).length; }, 0);
    return l.length ? fold(k, EN ? cnt(l.length, en) : ko + N(l.length) + "건", T("품목 " + N(n) + "개", cnt(n, "product")), function () { return lines(l); }, "mc-seen") : null;
  }
  // FDA 자료를 맞춰 본 회사인가 — 미국 허가가 있거나, 허가가 없어도 FDA 시설번호로 이어졌다(251)
  function fdaOn() { return lands().indexOf("US") >= 0 || !!(state.foreign && state.foreign.linked); }
  // 묶음 한 건 — 개정(또는 제조소)마다 날짜, 원문, 걸린 제품을 모두 보인다
  function bundleView(b) {
    var kind = sortOf(b.g);
    put([upto(), el("header", { "class": "mc-top mc-sh" }, el("div", null, el("p", { "class": "mc-kind" }, rowKind(b)), h1(setTitle(b)), setKo(b),
      el("p", { "class": "mc-meta" }, el("span", { "class": "mc-num" }, times(b))))), gaps(),
      b.list.map(function (g) {
        var all = g.hits.length ? g.hits : g.ended, day = g.cert ? "" : g.published;
        return el("section", { "class": "mc-sec" }, el("h2", { "class": "mc-num" }, day ? el("time", { datetime: day }, day) : ko("span", null, g.site || "")),
          el("div", { "class": "mc-one mc-bs" }, el("p", { "class": "mc-x" }, link("mc-p", "signal", g.id, ko("span", null, raw(g)))), because(g), el("p", { "class": "mc-m" }, tx(g, "src"), " ", original(g)),
            g.stages ? el("div", { "class": "mc-one" }, dues(g)) : null, all.length ? el("div", { "class": "mc-one mc-grid" }, prods(g, all, 12)) : null, drafts(g)));
      })]);
  }
  // 허가 자료 변경 — 최근 30일의 새 허가, 만료·취하, 변경. 날짜는 허가 자료에 적힌 것이다.
  function changes() {
    var what = { "new": T("신규 허가", "New licence"), changed: T("허가사항 변경", "Licence amended") };
    var list = function (l) { return el("ul", { "class": "mc-hist" }, l.map(function (c) {
      return el("li", null, el("time", { datetime: c.date }, c.date), el("div", null, name(c.product), el("small", null, what[c.kind] || pstatus(c.product) + T(", 회수·처분만 조회", ", recalls and actions only"))));
    })); }, all = state.changes;
    return sec(T("허가 변경", "Licence changes"), [list(all.slice(0, 5)), all.length > 5 ? fold("changes", T("허가 변경 " + N(all.length - 5) + "건 더 보기", "Show " + N(all.length - 5) + " more"), "", function () { return list(all.slice(5)); }) : null]);
  }
  function plain() {
    var all = state.products.filter(function (p) { return !D.ended(p); }).sort(byName);
    return !all.length ? null : sec(T("허가 품목 " + N(all.length) + "개", cnt(all.length, "licensed product")), [ptable(all.slice(0, 12)), all.length > 12 ? link("mc-more", "products", null, T(N(all.length - 12) + "개 더 보기", "Show " + N(all.length - 12) + " more")) : null]);
  }
  // 제품 이름은 허가된 국문 그대로, 영문 화면에는 제형을, 모르면 허가 자료의 영문 이름을 아래에 붙인다.
  function name(p, bare) { return [el("a", { "class": "mc-p", lang: EN && !p.abroad ? "ko" : null, href: "#product", on: { click: function (e) { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); go("product", p.seq); } } }, p.name), EN && !p.abroad && !bare && (p.dose || p.name_en || p.actives_en.length) ? el("small", null, doseOf(p) || p.name_en || p.actives_en.join(", ")) : null]; }

  // 시그널 한 줄 — 날짜, 무엇인지, 어느 제품인지, 기한.
  function when(g) {
    if (g.stages) return g.plan.next_due ? [g.plan.next_due, left(g.plan.next_due)] : [lastDue(g), g.dated && g.kind_code !== "renewal" ? T("만료", "expired") : T("기한 종료", "closed")];
    if (g.kind_code === "limit") return [g.published, /^mhra:/.test(g.id) ? T("MHRA 글 공개일", "MHRA article published") : /^ema-signal:/.test(g.id) ? T("EMA 권고 공개일", "EMA recommendation published") : T("EMA 표의 공개일", "Publication date in the table")];
    if (g.sites) return g.in_force ? [g.in_force, T("시행일", "In force")] : [g.published, T("고시일", "Issued")];
    if (g.due) return [g.due, tx(g, "due_label") + (daysTo(g.due) < 0 ? "" : ", " + left(g.due))];
    var n = -daysTo(g.published);
    return [g.published, n === 0 ? T("오늘 공개", "Posted today") : T(N(n) + "일 전 공개", "Posted " + cntDay(n) + " ago")];
  }
  // 회사 단위 처분의 범위 — 식약처 처분문에 적힌 범위 그대로. '제조업무정지'는 처분 이름이 제조업무정지일 때만 쓴다(과징금·경고·판매정지에는 쓰지 않는다).
  function told(g) { return g.brief && /정지/.test(g.brief.name); }   // 제목이 이미 범위를 말한다
  function reach(g) {
    var stop = /제조\s*업무\s*정지/.test([g.title].concat((g.lines || []).map(function (x) { return x.text; })).join(" ")), f = (g.forms || []).join(", "), dose = g.whole.indexOf("dosage_form") >= 0;
    return g.whole.map(function (k) {
      if (k === "clinical") return T("임상시험", "Clinical trials");
      if (k === "narcotic") return T("마약류", "Narcotics");
      if (k === "api") return T("원료의약품", "Active pharmaceutical ingredient");
      return k === "firm" ? stop ? T("전 제조업무정지", "All manufacturing suspended") : T("업체 전체", "Whole company") : k === "gmp_cert" ? T("GMP 적합판정", "GMP certificate") + (f && !dose ? ", " + f : "") : stop ? T("해당 제형" + (f ? "(" + f + ")" : "") + " 제조업무정지", (f || "Dosage form") + ": manufacturing suspended") : T((f || "제형") + " 전체", f ? "All " + f : "Whole dosage form");
    }).join(", ");
  }
  // 허가 목록에서 찾지 못한 제품 — 원문 제품명 그대로, 제품 화면으로 가는 링크는 없다. 이름을 모르면 그 사실만 적는다.
  var OFF = T("허가 목록과 이름이 다른 품목", "Name not matched to a licence");
  var UNPLACED = T("대상 품목 미확인", "Product not identified");   // 248 처분문에 제품 이름이 없거나 잇지 못했다
  function offs(g, titled) {
    if (g.unplaced) return el("ul", { "class": "mc-ps mc-off" }, el("li", null, UNPLACED));
    return !g.unlisted ? null : el("ul", { "class": "mc-ps mc-off" }, g.off.length ? g.off.map(function (n) { return el("li", null, ko("b", "", n), titled ? null : el("small", null, OFF)); }) : el("li", null, OFF));
  }
  // 회수·처분을 받은 업체 — 등록 회사와 다를 수 있다
  function whom(g) { return !g.target ? null : [g.kind_code === "recall" ? T("회수 업체 ", "Recalling company: ") : T("처분 업체 ", "Company sanctioned: "), ko("span", "", g.target)]; }
  // 등록 회사 제조소의 실사 — 실사일, 제조소, 지적 수. 모르는 칸은 적지 않는다.
  function visit(g) {
    var v = g.visit, out = [];
    if (!v) return null;
    if (v.date) out.push(el("span", { "class": "mc-num" }, T("실사일 ", "Inspected "), el("time", { datetime: v.date }, v.date)));
    if (v.site) out.push(el("span", null, T("제조소 ", "Site: "), ko("span", "", v.site)));
    if (v.count != null) out.push(el("span", null, T("지적 " + N(v.count) + "건", cnt(v.count, "observation"))));
    return out.reduce(function (l, x, i) { return l.concat(i ? [", ", x] : [x]); }, []);
  }
  // 긴 사유는 목록에서 세 줄까지만 보이고, 제목을 누르면 모두 읽는다.
  function long(g) { var s = tx(g, "summary"); return s.length > 90 || s.indexOf("\n") >= 0; }
  function card(g) {
    var w = when(g), all = g.hits.length ? g.hits : g.ended, hot = g.plan.next_due && daysTo(g.plan.next_due) <= HOT, kind = sortOf(g), body;
    if (kind === "own") body = el("div", null, (g.lines || []).map(function (x) { return el("p", { "class": "mc-x" }, tx(x, "text")); }),
      g.visit ? el("p", { "class": "mc-x" }, visit(g)) : null, g.target ? el("p", { "class": "mc-x" }, whom(g)) : null,
      g.brief ? el("p", { "class": "mc-x" }, term2(g)) : null, g.whole.length && !told(g) ? el("p", { "class": "mc-x" }, el("b", null, reach(g))) : null,
      g.consign ? given(g, all) : !all.length ? null : all.length > 1 || g.firmwide || g.unlisted || all[0].field === "name" ? el("div", { "class": "mc-one" }, prods(g, all, 4)) : el("p", { "class": "mc-x" }, T("허가 상태: ", "Licence status: ") + pstatus(all[0].product)), offs(g));
    else if (g.kind_code === "case") body = el("div", { "class": "mc-one" }, el("p", { "class": "mc-x mc-num" }, caseCount(g)), prods(g, all, 4), caseDocs(g));
    else if (g.stages) body = el("div", { "class": "mc-two" }, g.cert ? place(g) : prods(g, all, 3), el("div", null, el("h4", null, dueName(g)), dues(g)));
    else if (g.sites) body = el("div", { "class": "mc-one" }, tx(g, "in_force_text") ? el("p", { "class": "mc-x" }, tx(g, "in_force_text")) : null, el("h4", null, siteCount(g)),
      el("ul", { "class": "mc-ps" }, g.sites.map(function (x) { return el("li", null, ko("span", "", x.site), ko("small", "", x.scope)); })));
    else body = el("div", { "class": "mc-one mc-grid" }, prods(g, all, 4));
    return el("article", { "class": "mc-k" + (hot ? " mc-hot" : "") }, el("div", { "class": "mc-d" }, w[0] ? el("b", null, el("time", { datetime: w[0] }, w[0])) : null, el("span", null, w[1])),
      el("div", { "class": "mc-b" }, el("h3", null, link("mc-t", "signal", g.id, name3(g), "open|" + g.id)), koTitle(g), because(g),
        (kind === "own" || g.kind_code === "case") && long(g) ? [ko("p", "mc-m mc-cl", tx(g, "summary")), el("p", { "class": "mc-m mc-src" }, original(g))]
          : el("p", { "class": "mc-m" }, (kind === "own" || g.kind_code === "case") && tx(g, "summary") ? kor(tx(g, "summary")) : tx(g, g.auto ? "doc" : "src"), " ", doc(g), original(g)), body, drafts(g)));
  }
  // 위탁 제조소가 받은 처분(238) — 맡긴 제품은 눌러서 본다
  function given(g, all) { return fold("p|" + g.id, about(g, all), "", function () { return el("ul", { "class": "mc-ps" }, all.map(function (h) { return el("li", null, name(h.product), many(g, h)); })); }); }
  function many(g, h) { return (g.several || []).indexOf(h.seq) >= 0 ? el("small", null, T("제조소 2곳 이상", "Two or more sites")) : null; }
  // 제조소에 잇는 GMP 고시(244) — 제조소와 적합판정서에 적힌 제형 그대로
  function siteCount(g) { var l = []; g.sites.forEach(function (x) { if (l.indexOf(x.site) < 0) l.push(x.site); }); return T("제조소 " + N(l.length) + "곳", cnt(l.length, "site")); }
  function place(g) { return el("div", null, el("h4", null, T("제조소", "Site")), ko("p", "mc-x", g.site || "")); }
  // 동일 성분 회수(236) — 수는 서버가 센 그대로, 원문은 최근 것부터 모두
  function caseCount(g) {
    var n = g.case_count || 0, f = g.case_firms || 0;
    return T("회수 " + N(n) + "건, 업체 " + N(f) + "곳", cnt(n, "recall") + ", " + N(f) + (f === 1 ? " company" : " companies"));
  }
  function caseDocs(g) {
    var l = (g.cases || []).filter(function (d) { return /^https:\/\//.test(d.url || ""); });
    if (l.length < 2) return null;
    return fold("c|" + g.id, T("회수 " + N(l.length) + "건 조회", "Show " + cnt(l.length, "recall")), "", function () { return caseList(l); });
  }
  // 건마다 글이 따로 있을 때만 줄마다 잇는다. 모두 같은 자료 안내 화면이면 제목 옆 링크 하나로 충분하다.
  function caseList(l) {
    return el("ul", { "class": "mc-hist" }, l.map(function (d) {
      var t = kor(d.title || T("회수", "Recall"));
      return el("li", null, el("time", { datetime: d.published || "" }, d.published || ""), el("div", null, OPEN.test(d.url || "") || !/^https:\/\//.test(d.url || "") ? t
        : el("a", { "class": "mc-lnk", href: d.url, target: "_blank", rel: "noopener noreferrer" }, t)));
    }));
  }
  // 실사 문서 화면 — 명단에 있는 문서만 잇는다
  function doc(g) { return g.visit && g.visit.slug ? [el("a", { "class": "mc-lnk", href: (EN ? "/en" : "") + "/findings/doc/" + encodeURIComponent(g.visit.slug) + "/", rel: "noreferrer", "aria-label": T("지적 내용, ", "Observations, ") + ttl(g) }, T("지적 내용", "Observations")), " "] : null; }
  var OPEN = /^https:\/\/www\.data\.go\.kr\/data\/\d+\/openapi/;   // 공공데이터포털의 자료 안내 화면 — 그 건의 원문 글이 아니다
  function original(g) {
    // 기관이 공개를 끝낸 원문은 빈 화면으로 이어지므로 링크 대신 끝난 날을 적는다.
    if (g.closed && daysTo(g.closed) < 0) return el("span", { "class": "mc-gone" }, tx(g, "closed_by"), T(" 공개 종료 ", " posting ended "), el("time", { datetime: g.closed }, g.closed));
    if (!/^https:\/\//.test(g.url || "")) return null;
    var t = g.dated || OPEN.test(g.url) ? T("원문 자료", "Source data (Korean)") : g.stages ? T("공고 원문", "Notice (Korean)") : T("원문", /^https:\/\/[^/]+\.kr\//.test(g.url) ? "Source (Korean)" : "Source");
    return el("a", { "class": "mc-lnk", href: g.url, target: "_blank", rel: "noopener noreferrer", "aria-label": tx(g, "src") + ", " + t }, t);
  }
  // 이어진 까닭 — 허가 자료와 공고에 적힌 대로만. 영문 성분 이름은 자료가 줄 때만 옮긴다.
  function word1(g, text) {
    var en = (g.match || {}).en || {};
    return !EN ? text : text.split(", ").map(function (t) {
      var k = Object.keys(en).filter(function (x) { return t.indexOf(x) === 0; }).sort(function (a, b) { return b.length - a.length; })[0];
      return k ? (en[k] + " " + t.slice(k.length)).trim() : t;
    }).join(", ");
  }
  function wording(g, h) { return EN && h.field === "active" ? ingr(h.product, h.text) : word1(g, h.text); }
  function gradeOf(g, h) { return h.grade === "listed" ? tx(g.words, "listed") || T("공지 기재 등급", "grade stated in the notice") : h.grade === "blank" ? T("등급 표기 없음", "grade not stated") : ""; }
  function why(g, h) {
    if (h.field === "product") return "";
    if (h.field === "name") return sortOf(g) === "own" ? T("확인 필요", "To be confirmed") : T("제품명·업체명 일치", "Matched by product and company name");
    return [T("", "Licence: ") + wording(g, h), gradeOf(g, h)].filter(Boolean).join(", ");
  }
  function about(g, all) {
    var m = g.match || {}, f = all[0].field, n = all.length, base = ((m.families || [])[0] || { stems: [] }).stems[0] || (m.excipients || [])[0] || "", texts = {};
    if (g.kind_code === "case") return T("동일 성분·제형 품목 " + N(n) + "개", cnt(n, "product") + " with the same active ingredients and form");
    if (g.kind_code === "limit") return T("동일 성분 품목 " + N(n) + "개", cnt(n, "product") + " with the same active ingredient");
    if (g.consign) return T("위탁제조 품목 " + N(n) + "개", cnt(n, "product") + " made by this contract manufacturer");
    if (g.auto || f === "product" || f === "name" || f === "active" && !m.actives) return T("품목 " + N(n) + "개", cnt(n, "product"));
    all.forEach(function (h) { texts[wording(g, h)] = 1; });
    var same = g.form && all.every(function (h) { return h.product.dose; }), one = Object.keys(texts);
    return [f === "active" ? T("동일 성분 " + (same ? g.form : "품목") + " " + N(n) + "개", cnt(n, same ? all[0].product.dose.en.toLowerCase() : "product") + " with the same active ingredient")
      : EN ? [cnt(n, "product") + " containing ", ko("span", null, word1(g, base))] : base + " 함유 품목 " + N(n) + "개",
      one.length === 1 && !graded(g) ? [T(", 허가증 원료명 ", ", name on the licence: "), ko("span", null, one[0])] : null];
  }
  // 저절로 이은 공고(237) — 제목만으로 알 수 없는 글이 있어, 이어진 성분 이름을 제목 바로 아래에 적는다. 허가 자료에 적힌 그대로.
  function because(g) {
    if (!g.auto) return null;
    var l = [], all = g.hits.length ? g.hits : g.ended;
    all.forEach(function (h) { h.names.forEach(function (n) { if (l.indexOf(n) < 0) l.push(n); }); });
    if (!l.length) return null;
    return el("p", { "class": "mc-x" }, all[0].field === "excipient" ? T("해당 첨가제 ", "Excipient: ") : T("해당 성분 ", "Active ingredient: "), ko("b", "", l.slice(0, 3).join(", ")), l.length > 3 ? T(" 외 " + N(l.length - 3) + "개", " and " + N(l.length - 3) + " more") : null);
  }
  // 고시에 붙은 행정예고 — 따로 세지 않고 고시 줄 아래에 접는다
  function drafts(g) {
    var l = (g.refs || []).filter(function (r) { return r.draft && /^https:\/\//.test(r.url || ""); });
    return !l.length ? null : fold("n|" + g.id, l[0].org === "EMA" ? T("초안", "Draft") : T("행정예고", "Draft notice"), l.map(function (r) { return r.date; }).join(", "), function () {
      return el("ul", { "class": "mc-ps" }, l.map(function (r) { return el("li", null, el("a", { "class": "mc-lnk", href: r.url, target: "_blank", rel: "noopener noreferrer" }, kor(r.text))); }));
    });
  }
  function graded(g) { return !g.ref && g.hits.concat(g.ended).some(function (h) { return h.grade; }); }
  function prods(g, all, max) {
    var each = !g.ref && (graded(g) || all.some(function (h) { return h.field === "name"; })), li = function (h) {
      return el("li", null, name(h.product), each && why(g, h) ? ko("small", h.grade === "listed" ? "mc-cut" : "", why(g, h)) : null, h.note ? ko("small", "mc-cut", h.note) : null, D.ended(h.product) ? el("small", null, pstatus(h.product) + (h.product.ended ? " " + h.product.ended : "")) : null);
    }, ul = function (l) { return el("ul", { "class": "mc-ps" }, l.map(li)); }, rest = all.slice(max);
    return el("div", null, el("h4", null, about(g, all)), ul(all.slice(0, max)), rest.length ? fold("p|" + g.id, T("품목 " + N(rest.length) + "개 더 보기", "Show " + cnt(rest.length, "more product")), "", function () { return ul(rest); }) : null);
  }
  // 기한표 — 갈래마다 날짜가 달라도 모두 보인다. 지난 것은 날짜가 지났다는 사실만 적는다(냈는지는 모른다).
  function dueName(g) { return g.dated ? T("기한", "Dates") : tx(g.words, "track") ? T(g.words.track + "별 기한", "Deadlines by " + tx(g.words, "track").toLowerCase()) : term1; }
  var term1 = T("기한", "Deadlines");
  // 재심사기간과 판정서는 기간이 만료된 것이고, 그 밖은 기한이 끝난 것이다. 회사가 기한을 넘겼다는 말이 아니다.
  function dueText(x) {
    if (!x.due) return el("span", { "class": "mc-m" }, tx(x, "due_text").replace(/^제출기한은 /, "") || T("날짜 없음", "No date given"));
    var d = el("time", { datetime: x.due }, x.due);
    return x.passed ? el("span", { "class": "mc-past" }, d, /^(cert|reexam)$/.test(x.key) ? T(" 만료", " expired") : T(" 기한 종료", " closed")) : el("span", { "class": "mc-when" }, d, " ", el("small", null, left(x.due)));
  }
  function byDate(a, b) { var x = a.x.due || "9", y = b.x.due || "9"; return x < y ? -1 : x > y ? 1 : 0; }
  // 90일 넘게 지난 기한은 접고, 접힌 줄에도 날짜를 적는다. 남은 줄이 없으면 접지 않는다.
  function dues(g) {
    var all = every(g).sort(byDate), old = all.filter(function (r) { return r.x.passed && daysTo(r.x.due) < -SOON; }), now = all.filter(function (r) { return old.indexOf(r) < 0; });
    var list = function (l) { return el("ul", { "class": "mc-dt" }, l.map(function (r) {
      return el("li", null, el("span", null, tx(r.t, "label") ? el("b", null, tx(r.t, "label")) : null, el("span", null, tx(r.x, "label"))), dueText(r.x));
    })); };
    if (!now.length || !old.length) return list(all);
    var days = old.map(function (r) { return r.x.due; }).filter(function (d, i, l) { return l.indexOf(d) === i; });
    return [list(now), fold("d|" + g.id, T("종료된 기한 " + N(old.length) + "건", cnt(old.length, "closed deadline")), days.join(", "), list(old))];
  }
  // 회수는 모으기 시작한 날 뒤에 공개된 것만 있다
  function since() { var d = state.foreign && state.foreign.recall_from; return d ? T(d + " 이후 공개분", "Published since " + d) : ""; }
  // 250 을 적용하기 전(checks 없음) — 수입경보만 목록을 확인한 날이 줄마다 온다(listed_as_of). 483·경고서한은 날짜 없이 적는다.
  function alerted() { var d = state.signals.reduce(function (m, g) { return (g.listed_as_of || "") > m ? g.listed_as_of : m; }, ""); return d ? T("목록 확인 ", "List checked ") + d : ""; }
  // 확인 기록이 아직 없을 뿐인 갈래 — '조회 실패'도 0 도 아니므로 줄을 두지 않는다. 밀렸거나 받지 못한 것이 섞이면 '조회 실패'다.
  function norecord(recall) {
    var f = state.foreign, l = (f.checks || []).filter(function (x) { return (x.kind === "fda_recall") === recall; });
    return l.some(function (x) { return x.none; }) && !l.some(function (x) { return x.late || f.lost[x.kind]; });
  }
  function coverage() {
    var row = function (t, r) { return el("li", null, t, r ? el("span", { "class": "mc-num" }, r) : null); };
    // 조회 시각이 없는 자료는 조회한 자료에 두지 않는다. 제품이 없는 회사에는 제품이 있어야 뜻이 있는 항목을 적지 않는다.
    var ok = state.sources.filter(function (s) { return !s.stale && s.ok_at; }), off = state.sources.filter(function (s) { return s.stale; }), has = function (k) { return state.signals.some(function (g) { return g.visit ? k === "inspection" : sortOf(g) === k; }); };
    var far = state.foreign && fdaOn() ? state.foreign : null, chk = far && far.checks, FDA = { fda_recall: el("span", null, T("FDA 회수", "FDA recalls"), since() ? el("small", { "class": "mc-sb" }, since()) : null), fda_483: T("FDA 483", "FDA 483s"), fda_warning_letter: T("FDA 경고서한", "FDA warning letters"), fda_import_alert: T("FDA 수입경보", "FDA import alerts") };
    var seenAt = function (x) { return /^\d{4}-\d\d-\d\d$/.test(x.at) ? x.at : stamp(x.at).slice(0, 10); };   // 수입경보는 날짜만 온다. 네 줄의 모양이 같게 모두 한국 날짜로 적는다
    var us = !far ? [] : chk ? chk.filter(function (x) { return !x.late && !far.lost[x.kind]; }).map(function (x) { return row(FDA[x.kind], x.none ? "" : seenAt(x)); }) : [state.covered.us_recall ? row(T("FDA 회수", "FDA recalls"), since()) : null, state.covered.us_firm ? row(T("FDA 483·경고서한", "FDA 483s and warning letters")) : null, state.covered.us_firm ? row(T("FDA 수입경보", "FDA import alerts"), alerted()) : null].filter(Boolean);
    var firm = company.country ? [] : [["own", ownT()], ["inspection", T("식약처 GMP 실사", "MFDS GMP inspections")]], mine = [["regs", KIND.regs], ["cases", KIND.cases]];
    var stale = off.reduce(function (l, s) { return l.concat(s.kinds || []); }, []);
    // 조회 실패 = 실제로 밀렸거나 실패한 것만(12-30). 늘 붙던 고정 줄은 뺐다. 비면 칸째 감춘다 — '없음'·0 으로 적지 않는다.
    var miss = off.map(function (s) { return row(tx(s, "name"), s.ok_at ? T("마지막 조회 ", "Last checked ") + stamp(s.ok_at) : ""); }).concat(
      (chk || []).filter(function (x) { return x.late; }).map(function (x) { return row(FDA[x.kind], x.at ? T("마지막 조회 ", "Last checked ") + seenAt(x) : ""); }),
      firm.concat(state.total ? mine : []).filter(function (x) {
        return state.lost[x[0]] || !state.covered[x[0]] && stale.indexOf(x[0]) < 0 && (x[0] === "inspection" || !has(x[0]));
      }).map(function (x) { return row(x[1]); }));
    miss = missing().filter(function (x) { return x.at === "fail"; }).map(function (x) { return row(tx(x, "name")); }).concat(miss);
    var late = missing().filter(function (x) { return x.at === "wait"; }).map(function (x) { return row(tx(x, "name")); }), came = missing().filter(function (x) { return x.at === "new" || x.at === "done"; }).map(function (x) { return row(tx(x, "name")); });
    if (!ok.length && !us.length && !miss.length && !late.length && !came.length && !noteList()) return null;
    var s = sec(T("조회 범위", "Coverage"), [el("div", { "class": "mc-sc" },
      ok.length || us.length ? el("div", null, el("h4", null, T("조회한 자료", "Checked")), el("ul", null, ok.map(function (s) { return row(tx(s, "name"), stamp(s.ok_at)); }).concat(us))) : null,
      late.length ? el("div", null, el("h4", null, T("조회 중", "Loading")), el("ul", null, late)) : null, came.length ? el("div", null, el("h4", null, T("조회 완료", "Loaded")), el("ul", null, came)) : null,
      miss.length ? el("div", null, el("h4", null, T("조회 실패", "Not loaded")), el("ul", null, miss)) : null,
      noteList() ? el("div", null, el("h4", null, T("기타", "Other")), noteList()) : null), state.total || state.foreign || state.sites ? null : base()]);
    s.id = "mc-cov";
    return s;
  }

  var open = {};
  function fresh() { open = {}; }
  function redraw() { var h = here(); if (!state) return; if (h.v === "signal") signal(h.id); else if (h.v === "signals") home(); }

  // ── 시그널 한 건 ──────────────────────────────────────────
  function upto() { var f = here().f; return crumb("signals" + (f ? "/" + f : ""), TABS[0][1]); }
  function crumb(v, label) { return el("nav", { "class": "mc-back", "aria-label": T("상위 화면", "Back") }, link("mc-bk", v, null, [ic("chevron-left"), label])); }
  // 표의 해당 제품 칸(241) — 품목기준코드로 허가 자료의 제품을 찾아 적는다. 많으면 접는다.
  function seqCell(k, seqs) {
    var l = state.products.filter(function (p) { return seqs.indexOf(p.seq) >= 0; }).sort(byName), ul = function (x) { return el("ul", { "class": "mc-ps" }, x.map(function (p) { return el("li", null, name(p)); })); };
    return l.length <= 5 ? ul(l) : [ul(l.slice(0, 4)), fold(k, T("품목 " + N(l.length - 4) + "개 더 보기", "Show " + cnt(l.length - 4, "more product")), "", function () { return ul(l.slice(4)); })];
  }
  function cell(c, k) {
    if (c && c.seqs) return el("div", { "class": "mc-pr" }, seqCell(k, c.seqs));
    return c && [el("span", { "class": c.cut ? "mc-cut" : /^\d{4}-\d\d-\d\d$/.test(c.text) ? "mc-day" : null }, kor(tx(c, "text"))), tx(c, "sub") ? tx(c, "sub").split("\n").map(function (t) { return el("small", null, kor(t)); }) : null];
  }
  function signal(id) {
    if (/^set\|/.test(id)) {
      var gs = sets(groups(state)), hit = SORTS.reduce(function (l, x) { return l.concat(gs[x[0]]); }, []).filter(function (b) { return b.id === id; })[0];
      if (hit) { bundleView(hit); return; }
    }
    var g = state.signals.filter(function (x) { return x.id === id; })[0];
    if (!g) { put([upto(), h1(T("해당 규제 정보 없음", "Item not found"))]); return; }
    if (g.abroad) { abroadView(g); return; }
    var kind = sortOf(g), w = when(g), P = T("제품명", "Product"), L = T("허가증 원료명", "Name on the licence"), C = T("품목기준코드", "MFDS item code"), ST = T("허가 상태", "Licence status");
    var swap = g.hits.some(function (h) { return h.swap; }), GR = tx(g.words, "column") || T("공지 등급", "Notice grade"), SW = tx(g.words, "swap") || T("대체 등급", "Replacement");
    function status(h) { return pstatus(h.product) + (h.product.ended ? " " + h.product.ended : ""); }
    function grade(h) {
      return h.grade === "listed" ? el("span", { "class": "mc-cut" }, tx(g.words, "mark") || T("공지 기재", "Stated in the notice")) : h.grade === "blank" ? el("span", { "class": "mc-m" }, T("등급 표기 없음", "Grade not stated")) : T((tx(g.words, "listed") || "공지 등급") + "에 없음", "Not among the listed grades");
    }
    // 제품 수백 개가 걸린 공고 — 50개까지 보이고 나머지는 접는다
    function rows(list) {
      return list.length <= MANY ? rows1(list) : [rows1(list.slice(0, MANY)), fold("t|" + g.id, T("품목 " + N(list.length - MANY) + "개 더 보기", "Show " + cnt(list.length - MANY, "more product")), "", function () { return rows1(list.slice(MANY)); })];
    }
    function rows1(list) {
      if (graded(g)) return table([P, L, GR].concat(swap ? [SW] : []), list.map(function (h) { return [name(h.product), ko("span", null, wording(g, h)), grade(h)].concat(swap ? [h.swap] : []); }), "", swap ? { 3: T("대체 등급", "Replacement") } : null);
      return table(h1st(list) ? [P, L, ST] : [P, C, ST], list.map(function (h) { return [[name(h.product), kind === "own" && h.field === "name" ? el("small", null, why(g, h)) : null, many(g, h), h.note ? ko("small", "mc-cut", h.note) : null], h1st(list) ? ko("span", null, wording(g, h)) : el("span", { "class": "mc-num" }, h.seq), status(h)]; }));
    }
    function h1st(list) { return list[0].field === "active" || list[0].field === "excipient"; }
    function tableOf(t) { var x = table(t.head.map(function (h) { return tx(h, "text"); }), t.rows.map(function (r, n) { return r.map(function (c, i) { return i ? cell(c, "s|" + g.id + "|" + n) : c && [el("b", null, tx(c, "text")), tx(c, "sub") ? el("small", null, tx(c, "sub")) : null]; }); }), g.sites ? "mc-law" : ""); return tx(t, "title") ? sec(tx(t, "title"), x) : el("div", { "class": "mc-tb2" }, x); }
    // 표가 제품을 이미 적으면(241) 제품 표를 따로 두지 않는다
    var listed = (g.tables || []).some(function (t) { return t.rows.some(function (r) { return r.some(function (c) { return c && c.seqs; }); }); });
    var no = /^식약처 공고 (제.+호)$/.exec(g.src || ""), refs = g.refs || (kind === "term" ? [] : [{ text: g.title, text_en: g.title_en, org: g.src, org_en: g.src_en, date: g.published, url: g.url }]);
    // EMA 초안 지침 — 의견 받는 날짜는 회사의 기한이 아니라 기한 칸에 두지 않는다
    var asked = refs.filter(function (r) { return r.consult && !r.draft; })[0];
    function consult(c) {
      return sec(T("의견 수렴", "Public consultation"), table([T("문서 상태", "Status"), T("시작일", "Opened"), T("의견 마감일", "Comments close")],
        [[el("b", null, T("초안", "Draft")), el("time", { datetime: c.from }, c.from), el("time", { datetime: c.until }, c.until)]]));
    }
    function refList(l) {
      return l.length ? el("ul", { "class": "mc-refs" }, l.map(function (r) {
        var src = OPEN.test(r.url || "") ? T("원문 자료", "Source data") : T("원문", "Source");
        return el("li", null, el("b", null, tx(r, "org")), tx(r, "text").split("\n").map(function (t) { return el("span", null, t); }), r.date ? el("span", { "class": "mc-m mc-num" }, r.date) : null,
          /^https:\/\//.test(r.url || "") ? el("a", { "class": "mc-lnk", href: r.url, target: "_blank", rel: "noopener noreferrer", "aria-label": tx(r, "org") + ", " + tx(r, "text") + ", " + src }, src) : tx(r, "note") ? el("span", { "class": "mc-m" }, tx(r, "note")) : null);
      })) : null;
    }
    put([upto(), el("header", { "class": "mc-top mc-sh" }, el("div", null, el("p", { "class": "mc-kind" }, tx(g, "doc")), h1(name3(g, tx(g, "title_short"))), koTitle(g),
      el("p", { "class": "mc-meta" }, kind === "regs" && g.due ? el("span", null, tx(g, "due_label") + " ", el("time", { datetime: w[0] }, w[0]), daysTo(g.due) < 0 ? "" : ", " + left(g.due)) : el("span", null, tx(g, "src")),
        kind === "own" || kind === "cases" || kind === "regs" && !g.due ? el("time", { datetime: g.published }, g.published) : kind === "limit" ? el("span", null, w[1] + " ", el("time", { datetime: w[0] }, w[0])) : null, g.target ? el("span", null, whom(g)) : null, doc(g), original(g)))),
      g.visit ? el("p", { "class": "mc-x" }, visit(g)) : null, (g.lines || []).map(function (x) { return el("p", { "class": "mc-x mc-num" }, tx(x, "text")); }), because(g), tx(g, "summary") ? ko("p", "mc-sum", tx(g, "summary")) : null, gaps(),
      el("div", { "class": "mc-split" }, el("div", null,
        g.cert ? sec(T("제조소", "Site"), ko("p", "mc-x", g.site || "")) : null,
        g.sites ? sec(siteCount(g), table([T("제조소", "Site"), T("적합판정서 기재 범위", "Scope on the certificate")], g.sites.map(function (x) { return [ko("b", "", x.site), ko("span", "", x.scope)]; }), "mc-law")) : null,
        g.dated ? sec(dueName(g), dues(g)) : g.stages ? sec(dueName(g), table([tx(g.words, "track") || T("구분", "Type"), T("제출 자료", "Submission"), T("기한", "Deadline")], every(g).sort(byDate).map(function (r) { return [el("b", null, tx(r.t, "label")), tx(r.x, "label"), dueText(r.x)]; }))) : null,
        g.whole.length ? sec(T("처분 범위", "Scope of the action"), el("ul", { "class": "mc-zero" }, el("li", null, reach(g), term2(g)))) : null,
        kind === "limit" ? (g.tables || []).map(tableOf) : null,
        g.hits.length && !listed ? sec(about(g, g.hits), rows(g.hits)) : null,
        g.ended.length ? sec(T("만료·취하 품목 " + N(g.ended.length) + "개", cnt(g.ended.length, "expired or withdrawn product")), rows(g.ended)) : null,
        g.kind_code === "case" && (g.cases || []).length ? sec(caseCount(g), caseList(g.cases)) : null,
        g.unplaced ? sec(T("품목", "Product"), offs(g, true)) : null,
        g.unlisted ? sec(g.off.length ? T(OFF + " " + N(g.off.length) + "개", cnt(g.off.length, "product") + " not matched to a licence") : T("품목", "Product"), offs(g, true)) : null,
        asked ? consult(asked.consult) : null,
        kind === "limit" ? null : (g.tables || []).filter(function (t) { return !t.after; }).map(tableOf),
        // 고시의 부칙 — 원문 그대로 펼쳐 본다
        g.clauses ? el("div", { "class": "mc-tb2" }, fold("a|" + g.id, tx(g.clauses, "title"), "", function () { return el("ul", { "class": "mc-ps" }, g.clauses.lines.map(function (t) { return ko("li", null, t); })); })) : null,
        (g.steps || []).length ? sec(tx(g, "steps_for") || T("제출·확인 사항", "To submit or confirm"), el("ol", { "class": "mc-steps" }, g.steps.map(function (s) { return el("li", null, tx(s, "text"), tx(s, "sub") ? el("small", null, tx(s, "sub")) : null); }))) : null,
        (g.tables || []).filter(function (t) { return t.after; }).map(tableOf), noteList(g)),
        el("aside", null, kind === "term" && !g.dated ? sec(T("공고", "Notice"), facts([no ? [T("기관", "Agency"), T("식품의약품안전처", "Ministry of Food and Drug Safety (MFDS)")] : null, [T("번호", "Number"), no ? T(no[1], no[1].replace(/[제호]/g, "")) : tx(g, "src")], [T("공고일", "Published"), g.published],
          [T("대상", "Scope"), tx(g, "scope")], [T("대조 기준", "Matched by"), (g.hits[0] || g.ended[0]).field === "name" ? T("제품명·업체명", "Product and company name") : C]])) : null,
          sec(T("국내", "Korea"), refList(refs.filter(function (r) { return r.kr; }))), sec(T("근거", "Sources"), refList(refs.filter(function (r) { return !r.kr; })))))]);
  }

  // ── 제품 목록 ─────────────────────────────────────────────
  // 시그널이 있는 제품을 급한 순서로 먼저, 나머지는 가나다순. 찾기는 글자 하나 칸으로만 한다.
  var NOEX = T("첨가제 정보 없음", "no excipient data");
  function norm(s) { return String(s).normalize("NFKC").toLowerCase().replace(/[\s()·\-]/g, ""); }
  function hay(p) {
    return p.hay || (p.hay = [p.name, p.name_en, p.seq, p.excipients_known ? "" : NOEX].concat(p.actives_en, p.actives.map(function (i) { return i.name; }), p.excipients.map(function (i) { return i.name; })).map(norm).join("\n"));
  }
  function byName(a, b) { return a.name.localeCompare(b.name, "ko", { numeric: true }); }
  // 회사·제품에 난 것, 기한, 고시·가이드라인, 동일 성분 회수, EMA·MHRA 순.
  function rankOf(x) { return { own: 0, fda: 0, term: 1, regs: 2, cases: 3, limit: 4 }[sortOf(x.sig)]; }
  // 다른 회사 사례는 서버가 12개월로 자른다(236) — 화면에서 다시 나누지 않는다.
  function recent(p) { return sigs(p); }
  // 거르개와 그 순서는 여러 품목에 한꺼번에 걸린 공고(wide)를 빼고 정한다. 줄에는 모두 적는다.
  function picked(p) { return sigs(p).filter(function (x) { return !x.sig.wide; }); }
  function sigs(p) { return (state.bySeq[p.seq] || []).map(function (x, i) { return [x, i]; }).sort(function (a, b) { return rankOf(a[0]) - rankOf(b[0]) || a[1] - b[1]; }).map(function (x) { return x[0]; }); }
  function ptable(list, withSig, mixed) {
    return table([T("제품명", "Product"), T("주성분", "Active ingredient")].concat(withSig ? [T("규제 정보", "Regulatory items")] : []), list.map(function (p) {
      var sub = p.status === "active" ? (EN ? "" : doseOf(p) || word(p.otc)) : pstatus(p) + (p.ended ? " " + p.ended : "");
      if (p.abroad) sub = doseOf(p);
      if (mixed) sub = [LAND[p.country || "KR"], sub || doseOf(p)].filter(Boolean).join(", ");
      return [[name(p, mixed), sub ? ko("small", "", sub) : null], ko("span", "", EN && p.actives_en.length ? p.actives_en.join(", ") : p.actives.map(function (i) { return i.name; }).join(", ") || T("주성분 표기 없음", "Not stated"))].concat(withSig ? [recent(p).map(function (x) {
        var g = x.sig, k = sortOf(g);
        if (g.abroad) return el("span", { "class": "mc-sl" }, g.kind_code === "fda_recall" ? [tx(g, "kind"), g["class"]].filter(Boolean).join(", ") : name3(g), el("small", null, el("time", { datetime: g.published }, g.published)));
        return el("span", { "class": "mc-sl" }, name3(g), koTitle(g), el("small", null, [k === "term" ? when(g).join(" ") : k === "regs" || k === "own" && x.hit.field === "name" ? why(g, x.hit) : k === "own" && tx(g, "summary") ? "" : tx(g, "src")].filter(Boolean).join(", ")), k === "own" && tx(g, "summary") ? el("small", { "class": "mc-cl" }, tx(g, "summary")) : null);
      })] : []);
    }), withSig ? "mc-pt mc-pz" : "mc-pt");
  }
  function products() {
    if (lands().length || hasMade()) { world(); return; }
    var box = el("div"), timer, q = el("input", { id: "mc-q", type: "search", placeholder: T("제품명, 주성분, 첨가제", "Product name, active ingredient or excipient"), autocomplete: "off", spellcheck: "false", maxlength: "80",
      on: { input: function () { clearTimeout(timer); timer = setTimeout(function () { filter = blankFilter(); filter.q = q.value; draw(); }, 120); } } });
    q.value = filter.q;
    function draw(at) {
      var words = filter.q.split(/\s+/).map(norm).filter(Boolean), found = state.products.filter(function (p) { return words.every(function (w) { return hay(p).indexOf(w) >= 0; }); }).sort(byName);
      var live2 = found.filter(function (p) { return !D.ended(p); }), hot = live2.filter(function (p) { return picked(p).length; }), rest = live2.filter(function (p) { return !picked(p).length; });
      // 253 의약외품 — 있을 때만 묶음 제목 둘(의약품·의약외품). 찾은 수는 묶음마다 따로, 더한 수를 적지 않는다
      var quasi = state.quasi || [], qfound = quasi.filter(function (p) { return words.every(function (w) { return hay(p).indexOf(w) >= 0; }); });
      hot.sort(function (a, b) { return rankOf(picked(a)[0]) - rankOf(picked(b)[0]) || byName(a, b); });
      box.textContent = "";
      if (words.length || !found.length && !qfound.length) live.textContent = qfound.length ? counts(found.length, qfound.length, true) : found.length ? T("허가 품목 " + N(found.length) + "개", cnt(found.length, "product")) : state.total || quasi.length ? T("검색 결과 없음", "No results") : missing().length ? T("조회한 자료에 해당 사항 없음", "None found in the sources checked") : NOLIC;
      if (!found.length && !qfound.length) { add(box, el("p", { "class": "mc-empty" }, live.textContent)); if (!words.length) add(box, dmfSec()); return; }
      if (quasi.length && found.length) add(box, el("h2", { "class": "mc-grp" }, T("의약품 " + N(found.length) + "개", cnt(found.length, "medicine"))));   // 의약품이 0개면 제목도 없다
      function part(k, title, list, withSig, step) {
        if (!list.length) return;
        var n = Math.min(step, list.length - filter[k]), s = sec(title, [ptable(list.slice(0, filter[k]), withSig), n > 0 ? button("mc-more", T(N(n) + "개 더 보기", "Show " + N(n) + " more"), function () { var from = filter[k]; filter[k] += n; draw([k, from]); }) : null]);
        add(box, s);
        if (at && at[0] === k) s.querySelectorAll("tbody tr")[at[1]].querySelector("a").focus();
      }
      part("a", T("규제 정보가 있는 품목 " + N(hot.length) + "개", cnt(hot.length, "product") + " with regulatory items"), hot, true, 50);
      part("b", hot.length ? T("기타 품목 " + N(rest.length) + "개", cnt(rest.length, "other product")) : T("허가 품목 " + N(rest.length) + "개", cnt(rest.length, "product")), rest, false, 50);
      var ends = [["expired", T("유효기간만료 ", "")], ["withdrawn", T("취하·취소 ", "")]].map(function (e) {
        var l = found.filter(function (p) { return p.status === e[0]; });
        if (words.length && l.length) open[e[0]] = true;
        return l.length ? fold(e[0], T(e[1] + N(l.length) + "개", N(l.length) + " " + STATUS[e[0]].toLowerCase()), T("회수·처분만 조회", "Recalls and actions only"), function () { return ptable(l, l.some(function (p) { return recent(p).length; })); }) : null;
      });
      if (ends[0] || ends[1]) add(box, el("div", { "class": "mc-ends" }, ends));
      // 의약외품 묶음은 처음부터 펼쳐 50개까지, 그 아래에 등록한 원료(DMF)
      if (qfound.length) add(box, quasiPart(qfound, draw, words.length > 0));
      if (!words.length) add(box, dmfSec());
    }
    put([head("products"), search("mc-q", T("품목 검색", "Search products"), q), box]);
    draw();
  }

  // ── 제품 한 건 ────────────────────────────────────────────
  function product(seq, mine, moved) {
    var far = state.foreign && state.foreign.by[seq];
    if (far) { farView(far); settle(moved, view); return; }
    D.product(seq).then(function (p) {
      if (mine !== turn) return;
      if (!p) { put([crumb("products", TABS[1][1]), h1(T("해당 허가 품목 없음", "Product not found"))]); return; }
      productView(p); settle(moved, view);
    }).catch(function () { if (mine === turn) failed(function () { show(); }, T("허가 품목 조회 실패", "Could not load the product")); });
  }
  // 첨가제 옆 표시와 시그널은 이어진 자료가 있을 때만 나온다. 없을 때 괜찮다는 말을 적지 않는다.
  function productView(p) {
    var hits = recent(p), mats = p.materials.length ? p.materials : p.actives, ST = T("규격", "Standard"), AM = T("분량", "Amount");
    function sigline(x) {
      var g = x.sig, k = sortOf(g), w = when(g), t = el("time", { datetime: w[0] }, w[0]);
      return el("li", null, el("span", { "class": "mc-m" }, KIND[k]), el("div", null, link("mc-p", "signal", g.id, name3(g)), koTitle(g),
        el("small", null, [x.hit.field === "product" ? x.hit.note || "" : x.hit.field === "name" ? why(g, x.hit) : T("허가증 원료명 ", "") + why(g, x.hit), k === "regs" || k === "own" && tx(g, "summary") ? "" : tx(g, "src")].filter(Boolean).join(", ")), k === "own" && tx(g, "summary") ? el("small", { "class": "mc-cl" }, tx(g, "summary")) : null),
        k === "regs" && g.due ? el("span", { "class": "mc-past" }, T(g.due_label + " ", ""), t) : k === "term" ? el("span", { "class": "mc-when" }, t, " ", el("small", null, w[1])) : el("span", null, t));
    }
    function hist(l) { return el("ul", { "class": "mc-hist" }, l.map(function (x) { return el("li", null, el("time", { datetime: x.date }, x.date), ko("span", "", x.what)); })); }
    var ex = p.excipients.map(function (i) { return { i: i, m: hits.filter(function (x) { return x.hit.field === "excipient" && (x.hit.names || []).indexOf(i.name) >= 0; }) }; });
    ex.sort(function (a, b) { return (b.m.length ? 1 : 0) - (a.m.length ? 1 : 0); });
    var docs = [["ee", T("효능·효과", "Indications")], ["ud", T("용법·용량", "Dosage")], ["nb", T("사용상의 주의사항", "Precautions")], ["ii", T("첨부문서", "Package insert")]].filter(function (d) { return p.docs[d[0]]; })
      .map(function (d) { return [d[1], p.docs[d[0]], T("PDF", "PDF")]; });
    if (p.url) docs.push([T("허가 정보", "Licence page"), p.url, T("식약처 조회", "View on MFDS")]);
    put([crumb("products", TABS[1][1]), el("header", { "class": "mc-top" }, el("div", null, ko("h1", "", p.name),
      el("p", { "class": "mc-meta" }, EN && p.name_en ? el("span", null, p.name_en) : null, kinds(p).map(function (k) { return ko("span", "", k); }), el("span", null, pstatus(p) + (p.ended ? " " + p.ended : "")),
        state.as_of ? el("span", { "class": "mc-num" }, T("식약처 허가 자료 ", "MFDS licence data ") + stamp(state.as_of)) : null))), gaps("sources"),
      el("div", { "class": "mc-split" }, el("div", null,
        hits.length ? sec(T("규제 정보 " + N(hits.length) + "건", cnt(hits.length, "regulatory item")), el("ul", { "class": "mc-sg" }, hits.map(sigline))) : null,
        sec(T("주성분", "Active ingredient"), table([T("성분", "Ingredient"), AM, ST], mats.map(function (m) { return [ko("b", "", ingr(p, m.name)), m.per || m.amount ? ko("span", "", [m.per && m.per + " 중", m.amount].filter(Boolean).join(" ")) : null, m.spec ? ko("span", "", m.spec) : null]; }))),
        sec(p.excipients_known ? T("첨가제 " + N(ex.length) + "개", cnt(ex.length, "excipient")) : T("첨가제", "Excipients"),
          p.excipients_known ? el("ul", { "class": "mc-ig" }, ex.map(function (x) { return el("li", null, ko("b", "", x.i.name), x.m.length ? el("span", null, x.m.map(function (y) { return link("mc-lnk", "signal", y.sig.id, tx(y.sig, "tag") || tx(y.sig, "src").split(",")[0]); })) : null); }))
            : el("p", null, T("첨가제 정보 없음", "No excipient data"))),
        p.history.length ? sec(T("변경 이력", "Change history"), [hist(p.history.slice(0, 5)), p.history.length > 5 ? fold("hist", T("이전 " + N(p.history.length - 5) + "건", N(p.history.length - 5) + " earlier"), "", hist(p.history.slice(5))) : null]) : null),
        el("aside", null, sec(T("허가사항", "Licence details"), facts([[T("업체", "Company"), p.entp], [T("저장방법", "Storage"), p.storage], [T("유효기간", "Shelf life"), p.valid_term], [T("포장단위", "Pack size"), p.pack], [T("수탁제조업체", "Contract manufacturer"), p.contract],
          [T("성상", "Appearance"), p.chart], [T("허가일", "Licensed"), p.permit_date],
          [T("품목허가 유효기간", "Licence valid until"), p.licence_until], [T("갱신 신청 기한", "Renewal application deadline"), p.renew_due], [T("품목기준코드", "MFDS item code"), p.seq]])),
          docs.length ? sec(T("식약처 원문", "MFDS documents (Korean)"), el("ul", { "class": "mc-ig" }, docs.map(function (d) {
            return el("li", null, d[0], el("a", { "class": "mc-lnk", href: d[1], target: "_blank", rel: "noopener noreferrer", "aria-label": d[0] + ", " + d[2] }, d[2]));
          }))) : null))]);
  }

  // ── 해외 허가 제품과 제조사(246·247·249) ──────────────────
  // 자료가 온 회사에서만 그린다. 나라마다 세는 단위가 달라 수를 더하지 않는다.
  // 제품의 차례: 의약품(한국·미국·EU) 다음 의약외품, DMF 자리, 맨 끝이 라벨에 제조소로 적힌 제품이다.
  var LAND = { KR: T("한국", "Korea"), US: T("미국", "US"), EU: "EU" }, MADE = T("라벨에 제조소로 기재된 미국 품목", "US products with labels naming this company as a manufacturer");
  function land(k) { return el("span", { "class": "mc-c" }, LAND[k]); }
  function farAll() { return state && state.foreign ? state.foreign.products : []; }
  // 원 포장 표시가 없는 라벨과 판매 중단은 수에 넣지 않고 아래에 접는다
  function listed(k) { return farAll().filter(function (p) { return p.country === k && p.status === "active" && !p.unmarked; }); }
  function lands() { return ["US", "EU"].filter(function (k) { return farAll().some(function (p) { return p.country === k; }); }); }
  function hasMade() { return !!(state && state.foreign && state.foreign.made.rx.length + state.foreign.made.otc.length); }
  function tabless() { return !!state && (maker() || !D.productsTab(state)); }
  function maker() { return !!(state && !state.total && !lands().length && (state.sites || state.foreign)); }
  function makerName() {
    var s = state.sites || {}, api = (s.sites || []).some(function (x) { return x.certs.some(function (c) { return c.product_kind === "원료의약품"; }); });
    return [api ? T("원료의약품 제조사", "API manufacturer") : "", s.maker ? T("수탁제조사", "Contract manufacturer") : ""].filter(Boolean).join(", ") || T("제조소", "Manufacturing site");
  }
  // 제조소와 적합판정서 — 유효한 것만. 자료에 없는 것을 '없음'으로 적지 않는다.
  function plants() {
    var s = state.sites, c = s.certs || {}, rows = [];
    (s.sites || []).forEach(function (x) { x.certs.forEach(function (y) {
      var n = y.valid_until ? daysTo(y.valid_until) : 999;
      rows.push([[ko("b", "", x.name), ko("small", "", x.addr)], [ko("span", "", word(y.product_kind)), y.scope ? ko("small", "", y.scope) : null],
        y.valid_until ? [el("time", { datetime: y.valid_until }, y.valid_until), n <= SOON ? el("small", null, left(y.valid_until)) : null] : null]);
    }); });
    if (!rows.length && !c.last_ended) return null;
    var url = /^https:\/\//.test(c.url || "") ? el("a", { "class": "mc-lnk", href: c.url, target: "_blank", rel: "noopener noreferrer" }, tx(c, "name") || T("원문 자료", "Source data (Korean)")) : null;
    return sec(T("제조소와 GMP 적합판정서", "Sites and GMP certificates"), [rows.length ? table([T("제조소", "Site"), T("범위", "Scope"), T("유효기간", "Valid until")], rows, "mc-pl")
      : facts([[T("마지막 유효기간", "Last certificate valid until"), c.last_ended]]), el("p", { "class": "mc-m mc-from" }, url, c.as_of ? el("span", { "class": "mc-num" }, c.as_of) : null)]);
  }
  // 허가 자료에 위탁제조업체로 적힌 국내 제품
  function consigned() {
    var m = state.sites && state.sites.maker, n = open.con ? 1e9 : 12;
    if (!m || !(m.items || []).length) return null;
    var url = m.evidence_url && /^https:\/\//.test(m.evidence_url) ? el("p", { "class": "mc-m mc-from" }, el("a", { "class": "mc-lnk", href: m.evidence_url, target: "_blank", rel: "noopener noreferrer" }, T("제조소 확인 자료", "Source for the site name"))) : null;
    return sec(T("수탁제조 국내 품목 " + N(m.total) + "개", cnt(m.total, "Korean product") + " made here"), [
      table([T("제품명", "Product"), T("허가 업체", "Licence holder")], m.items.slice(0, n).map(function (x) { return [[ko("b", "", x.item_name), x.several ? el("small", null, T("제조소 2곳 이상", "Two or more sites")) : null], ko("span", "", x.entp_name)]; }), "mc-pt"),
      m.items.length > n ? button("mc-more", T(N(m.items.length - n) + "개 더 보기", "Show " + N(m.items.length - n) + " more"), function () { open.con = true; redraw(); }, "con") : m.total > m.items.length && open.con ? el("p", { "class": "mc-m mc-from" }, T(N(m.total) + "개 중 " + N(m.items.length) + "개", N(m.items.length) + " of " + N(m.total))) : null, url]);
  }
  var ROLE = { api_manufacture: T("원료 제조", "API manufacture"), manufacture: T("제조", "Manufacture"), analysis: T("시험", "Analysis"), pack: T("포장", "Pack"), label: T("라벨 부착", "Label"), repack: T("재포장", "Repack"), relabel: T("라벨 교체", "Relabel"), sterilize: T("멸균", "Sterilize") };
  // 라벨에 제조소로 적힌 제품 — 라벨에 적힌 것만이라 개수를 적지 않는다. 라벨을 낸 회사마다 한 줄, 가장 최근 라벨.
  function madeRows(l) {
    var out = [];
    l.forEach(function (x) {
      var by = {}, ls = (x.labels || []).length ? x.labels : [x];
      ls.slice().sort(function (a, b) { return (a.label_date || "") < (b.label_date || "") ? 1 : -1; }).forEach(function (y) {
        var k = y.label_firm || "";
        if (by[k]) return;
        by[k] = 1; out.push({ name: y.name || x.name, firm: k, roles: y.roles || x.roles || [], quote: y.quote || "", date: y.label_date || "", url: D.official(y.url) });
      });
    });
    return out;
  }
  function madeSec(step) {
    if (!hasMade()) return null;
    var m = state.foreign.made, both = m.rx.length && m.otc.length, part = function (k, title) {
      var all = madeRows(m[k]), n = open["made" + k] ? all.length : step;
      return !all.length ? null : el("div", { "class": both ? "mc-tb2" : null }, both ? el("h3", { "class": "mc-h3" }, title) : null, table([T("제품명", "Product"), T("라벨 발행 회사", "Label issued by"), T("라벨 기재 역할", "Role on the label"), T("라벨 날짜", "Label date"), T("원문", "Source")], all.slice(0, n).map(function (x) {
        return [el("b", null, x.name), x.firm, x.roles.length ? x.roles.map(function (r) { return ROLE[r] || r; }).join(", ") : x.quote ? el("span", { lang: "en", "class": "mc-t3" }, x.quote) : null, x.date ? el("time", { datetime: x.date }, x.date) : null,
          x.url ? el("a", { "class": "mc-lnk", href: x.url, target: "_blank", rel: "noopener noreferrer", "aria-label": x.name + ", DailyMed" }, "DailyMed") : null];
      }), "mc-made"), all.length > n ? button("mc-more", T("더 보기", "Show more"), function () { open["made" + k] = true; if (here().v === "products") world(); else redraw(); }, "made|" + k, title + T(" 더 보기", ", show more")) : null);
    };
    var s = sec(MADE, [part("rx", word("전문의약품")), part("otc", word("일반의약품"))]);
    s.querySelector("h2").id = "mc-made";
    return s;
  }
  // 허가번호 — 번호가 없는 OTC 기준 제품은 원천에 적힌 구분 그대로
  function permitNo(p) { return p.permit_no ? p.permit_no.replace(/^([A-Z]+)(\d+)$/, "$1 $2") : p.permit_kind; }
  function doses(p) { return p.actives.map(function (a) { return [a.name, a.strengths.slice(0, 4).join(", ") + (a.strengths.length > 4 ? T(" 외 " + (a.strengths.length - 4) + "개", " and " + (a.strengths.length - 4) + " more") : "")].filter(Boolean).join(" "); }).join("; "); }
  function ftable(k, l) {
    var us = k === "US";
    return table([T("제품명", "Product"), T("유효성분", "Active ingredient"), us ? T("허가번호", "Application number") : T("허가일", "Authorised")], l.map(function (p) {
      var sub = [doseOf(p), p.own ? "" : p.firm].filter(Boolean).join(", ");
      return [[name(p), sub ? el("small", null, sub) : null], us ? doses(p) : p.actives.map(function (a) { return a.name; }).join(", "), us ? el("span", { "class": "mc-num" }, permitNo(p)) : p.approved ? el("time", { datetime: p.approved }, p.approved) : null];
    }), "mc-pt mc-pf");
  }
  function farHay(p) {
    return p.hay || (p.hay = [p.name, p.generic, p.permit_no, permitNo(p), p.firm, p.holder, p.permit_kind].concat(p.actives.map(function (a) { return a.name; }), p.products.map(function (x) { return x.product_key; })).map(norm).join("\n"));
  }
  // 제품 목록 — 해외 제품이 있는 회사
  function world() {
    var box = el("div"), bar = el("div"), timer, all = (state.total ? ["KR"] : []).concat(lands());
    var q = el("input", { id: "mc-q", type: "search", placeholder: T("제품명, 주성분, 첨가제, 허가번호", "Name, ingredient, excipient or licence number"), autocomplete: "off", spellcheck: "false", maxlength: "80",
      on: { input: function () { clearTimeout(timer); timer = setTimeout(function () { var at = filter.land; filter = blankFilter(); filter.land = at; filter.q = q.value; draw(); }, 120); } } });
    q.value = filter.q;
    if (all.indexOf(filter.land) < 0) filter.land = "";
    var act = state.products.filter(function (p) { return p.status === "active"; }).length;
    function tabs() {
      bar.textContent = "";
      if (all.length < 2) return;
      add(bar, el("nav", { "class": "mc-f mc-fl", "aria-label": T("국가", "Country") }, el("ul", null, [""].concat(all).map(function (k) {
        var n = k && (k === "KR" ? act : listed(k).length);
        return el("li", null, el("button", { type: "button", "class": "mc-fi", "aria-current": filter.land === k ? "true" : null, on: { click: function () { var s = filter.q; filter = blankFilter(); filter.q = s; filter.land = k; tabs(); draw(); bar.querySelector("[aria-current]").focus(); } } },
          el("span", null, k ? LAND[k] : T("전체", "All")), n ? [" ", el("b", null, N(n))] : null));
      }))));
    }
    function draw(at) {
      var words = filter.q.split(/\s+/).map(norm).filter(Boolean), on = function (k) { return !filter.land || filter.land === k; };
      var ours = !on("KR") ? [] : state.products.filter(function (p) { return words.every(function (w) { return hay(p).indexOf(w) >= 0; }); }).sort(byName);
      var far = farAll().filter(function (p) { return on(p.country) && words.every(function (w) { return farHay(p).indexOf(w) >= 0; }); }).sort(byName);
      var qf = !on("KR") ? [] : (state.quasi || []).filter(function (p) { return words.every(function (w) { return hay(p).indexOf(w) >= 0; }); });   // 253
      var live2 = ours.filter(function (p) { return !D.ended(p); }), sell = far.filter(function (p) { return p.status === "active" && !p.unmarked; }), hot = live2.concat(sell).filter(function (p) { return picked(p).length; }), mixed = hot.some(function (p) { return p.country !== hot[0].country; });
      hot.sort(function (a, b) { return rankOf(picked(a)[0]) - rankOf(picked(b)[0]) || byName(a, b); });
      box.textContent = "";
      if (words.length) live.textContent = ours.length + far.length + qf.length ? T("검색 결과 있음", "Products found") : T("검색 결과 없음", "No results");
      if (!ours.length && !far.length && !qf.length) add(box, el("p", { "class": "mc-empty" }, T("검색 결과 없음", "No results")));
      function part(k, title, list, draw1) {
        if (!list.length) return;
        var n = Math.min(50, list.length - filter[k]), s = sec(title, [draw1(list.slice(0, filter[k])), n > 0 ? button("mc-more", T(N(n) + "개 더 보기", "Show " + N(n) + " more"), function () { var from = filter[k]; filter[k] += n; draw([k, from]); }, "more|" + k) : null]);
        add(box, s);
        if (at && at[0] === k) s.querySelectorAll("tbody tr")[at[1]].querySelector("a").focus();
      }
      // 두 나라 넘게 섞이면 수를 더하지 않는다
      part("a", mixed ? T("규제 정보가 있는 품목", "Products with regulatory items") : T("규제 정보가 있는 품목 " + N(hot.length) + "개", cnt(hot.length, "product") + " with regulatory items"), hot, function (l) { return ptable(l, true, true); });
      var rest = function (l) { return l.filter(function (p) { return !picked(p).length; }); }, head2 = function (k, n) { return hot.length ? T("기타 " + LAND[k] + " 품목 " + N(n) + "개", "Other products, " + LAND[k] + ": " + N(n)) : T(LAND[k] + " 품목 " + N(n) + "개", LAND[k] + ": " + cnt(n, "product")); };
      var kr = rest(live2), us = rest(sell.filter(function (p) { return p.country === "US"; })), eu = rest(sell.filter(function (p) { return p.country === "EU"; }));
      part("b", head2("KR", kr.length), kr, function (l) { return ptable(l, false); });
      part("u", head2("US", us.length), us, function (l) { return ftable("US", l); });
      part("e", head2("EU", eu.length), eu, function (l) { return ftable("EU", l); });
      var ends = ["expired", "withdrawn"].map(function (e) { return [e, e === "expired" ? T("한국 유효기간만료 ", "Korea, expired: ") : T("한국 취하·취소 ", "Korea, withdrawn: "), ours.filter(function (p) { return p.status === e; }), T("회수·처분만 표시", "Recalls and actions only"), "KR"]; })
        .concat([["discontinued", T("미국 판매 중단 ", "US, discontinued: "), "discontinued"], ["tentative", T("미국 잠정승인 ", "US, tentative approval: "), "tentative"]].map(function (e) { return [e[0], e[1], far.filter(function (p) { return p.status === e[2]; }), e[0] === "discontinued" ? T("회수만 표시", "Recalls only") : "", "US"]; }),
          [["unmarked", T("원 포장 표시가 없는 미국 라벨 품목 ", "US labels without an original packager mark: "), far.filter(function (p) { return p.status === "active" && p.unmarked; }), "", "US"]]).map(function (e) {
          var l = e[2];
          if (words.length && l.length) open[e[0]] = true;
          return l.length ? fold(e[0], e[1] + N(l.length) + T("개", ""), e[3], function () { return e[4] === "US" ? ftable("US", l) : ptable(l, l.some(function (p) { return recent(p).length; })); }) : null;
        }).filter(Boolean);
      if (ends.length) add(box, el("div", { "class": "mc-ends" }, ends));
      if (qf.length) add(box, quasiPart(qf, draw, words.length > 0));
      if (!words.length && on("KR")) add(box, dmfSec());
      if (!words.length && (!filter.land || filter.land === "US")) add(box, madeSec(12));
    }
    var find = all.length ? search("mc-q", T("품목 검색", "Search products"), q) : null;
    put([head("products"), bar, find, box]);
    tabs(); draw();
  }
  // 253 의약외품 — 품목 화면으로 잇지 않는다(상세 칸이 의약품과 다르다). 주성분 대신 허가 자료의 분류를 보인다.
  // 이름이 여럿이면 셋까지 한 줄씩 보이고 나머지는 접는다. 접힌 이름이 찾기에 걸리면 펼쳐 둔다.
  function qnames(p) {
    var row = function (n) { return ko("b", "mc-qn", n); }, rest = p.names.slice(3), k = "qn|" + p.seq, d;
    if (!rest.length) return p.names.map(row);
    var words = filter.q.split(/\s+/).map(norm).filter(Boolean), hit = words.some(function (w) { return rest.some(function (n) { return norm(n).indexOf(w) >= 0; }) && !p.names.slice(0, 3).some(function (n) { return norm(n).indexOf(w) >= 0; }); });
    d = el("details", { "class": "mc-fold mc-qf", open: hit || !!open[k], on: { toggle: function () { if (!words.length) open[k] = d.open; } } },
      el("summary", { "data-k": k }, el("span", null, T("외 " + N(rest.length) + "개", N(rest.length) + " more")), ic("chevron-down")), rest.map(row));
    return p.names.slice(0, 3).map(row).concat(d);
  }
  function qtable(list) {
    return table([T("품목", "Product"), T("분류", "Category")], list.map(function (p) {
      var sub = p.status === "active" ? "" : pstatus(p) + (p.ended ? " " + p.ended : "");
      return [[qnames(p), sub ? ko("small", "", sub) : null], p.class_name ? ko("span", "", p.class_name) : null];
    }), "mc-pt");
  }
  // 의약외품 묶음 — 50개까지 보이고 뒤는 '더 보기'. 취하·만료는 접는다. redraw 는 더 보기 뒤 다시 그리기, found 는 찾기 결과(받은 것 안에서 센 수)
  function quasiPart(list, redraw, found) {
    list = list.slice().sort(function (a, b) { return byName({ name: a.names[0] }, { name: b.names[0] }); });   // 이름 앞 번호로 줄 세우지 않는다
    var qlive = list.filter(function (p) { return !D.ended(p); }), qend = list.filter(function (p) { return D.ended(p); }), box = el("div");
    // 다 받지 못했으면 받은 수를 전체처럼 적지 않는다(덜 받은 것은 머리 아래 줄이 알린다)
    var part1 = !found && state.quasi_got < state.quasi_total;
    add(box, el("h2", { "class": "mc-grp" }, part1 ? T("의약외품 전체 " + N(state.quasi_total) + "개 중 " + N(list.length) + "개", N(list.length) + " of " + cnt(state.quasi_total, "quasi-drug"))
      : T("의약외품 " + N(list.length) + "개", cnt(list.length, "quasi-drug"))));
    if (qlive.length) {
      var qn = Math.min(50, qlive.length - filter.qa);
      add(box, el("div", { "class": "mc-sec" }, [qtable(qlive.slice(0, filter.qa)), qn > 0 ? button("mc-more", T(N(qn) + "개 더 보기", "Show " + N(qn) + " more"), function () { filter.qa += qn; (redraw || show)(); }) : null]));
    }
    if (found && qend.length) open.qend = true;   // 찾기에 걸린 취하·만료는 의약품처럼 펼쳐 보인다
    if (qend.length) add(box, el("div", { "class": "mc-ends" }, fold("qend", T("취하·만료 " + N(qend.length) + "개", N(qend.length) + " withdrawn or expired"), "", function () { return qtable(qend); })));
    return box;
  }
  // 신청인이 이 회사인 원료의약품 등록(DMF). 0건이면 그리지 않는다. 품목에는 잇지 않는다.
  function dmfSec() {
    var l = state.dmf || [];
    if (!l.length) return null;
    var rows = function (x) { return x.map(function (d) { return [ko("span", "", d.no), d.ingr ? ko("span", "", d.ingr) : null, d.maker ? ko("span", "", d.maker) : null, d.country ? ko("span", "", d.country) : null, d.reg]; }); };
    var heads = [T("등록번호", "DMF no."), T("성분", "Ingredient"), T("제조소", "Manufacturing site"), T("제조국", "Country"), T("등록일", "Registered")];
    var title = state.dmf_got < state.dmf_total ? T("등록한 원료(DMF) 전체 " + N(state.dmf_total) + "건 중 " + N(l.length) + "건", N(l.length) + " of " + N(state.dmf_total) + " registered APIs (DMF)")
      : T("등록한 원료(DMF) " + N(l.length) + "건", N(l.length) + " registered API" + (l.length === 1 ? "" : "s") + " (DMF)");
    return sec(title,
      [table(heads, rows(l.slice(0, 12))), l.length > 12 ? fold("dmf", T(N(l.length - 12) + "건 더 보기", "Show " + N(l.length - 12) + " more"), "", function () { return table(heads, rows(l.slice(12))); }) : null]);
  }
  // 해외 제품 한 건
  function farView(p) {
    var us = p.country === "US", hits = recent(p), many1 = p.actives.length > 1, src = p.url ? el("a", { "class": "mc-lnk", href: p.url, target: "_blank", rel: "noopener noreferrer" }, !us ? T("EMA 조회", "View on EMA") : /dailymed/.test(p.url) ? T("DailyMed 조회", "View on DailyMed") : T("Drugs@FDA 조회", "View on Drugs@FDA")) : null;
    var ndc = p.products.some(function (x) { return x.source === "us_ndc"; }), step = open.ndc ? 1e9 : 20;
    var amount = function (x) { return many1 ? (x.ingredients || []).map(function (n, i) { return [n, D.strength((x.strengths || [])[i])].filter(Boolean).join(" "); }).join("; ") : (x.strengths || []).map(D.strength).join(", "); };
    var cap = function (s) { s = String(s || ""); return s.charAt(0) + s.slice(1).toLowerCase(); };
    var routes = []; p.products.forEach(function (x) { [].concat(x.route || []).forEach(function (r) { if (routes.indexOf(cap(r)) < 0) routes.push(cap(r)); }); });
    put([crumb("products", TABS[1][1]), el("header", { "class": "mc-top" }, el("div", null, h1(p.name, "en"), el("p", { "class": "mc-meta" }, el("span", null, us ? LAND.US : T("EU 중앙허가", "EU centrally authorised")), p.otc ? el("span", null, word(p.otc)) : null,
        el("span", null, p.status !== "active" ? STATUS[p.status] || p.status : us ? T("판매 중", "Marketed") : T("허가 유효", "Authorised")), p.unmarked ? el("span", null, T("라벨에 원 포장 표시 없음", "No original packager mark on the label")) : null,
        p.as_of ? el("span", { "class": "mc-num" }, T(us ? "FDA 자료 " : "EMA 자료 ", us ? "FDA data " : "EMA data ") + String(p.as_of).slice(0, 10)) : null))), gaps(true),
      el("div", { "class": "mc-split" }, el("div", null,
        hits.length ? sec(T("규제 정보 " + N(hits.length) + "건", cnt(hits.length, "regulatory item")), el("ul", { "class": "mc-sg" }, hits.map(function (x) {
          var g = x.sig; return el("li", null, el("span", { "class": "mc-m" }, tx(g, "doc")), el("div", null, link("mc-p", "signal", g.id, name3(g)), g.abroad && abroadSub(g) ? el("small", null, abroadSub(g)) : null), el("time", { datetime: g.published }, g.published));
        }))) : null,
        p.actives.length ? sec(T("유효성분", "Active ingredient"), el("ul", { "class": "mc-ig" }, p.actives.map(function (a) { return el("li", null, el("b", null, a.name), a.unii ? el("span", { "class": "mc-m mc-num" }, "UNII " + a.unii) : null); }))) : null,
        us ? sec(T("함량·제형", "Strengths and forms"), [table([ndc ? "NDC" : T("제품번호", "Product number"), T("함량", "Strength"), T("제형", "Dosage form"), T("포장", "Package")], p.products.slice(0, step).map(function (x) {
          var pk = x.packages || [];
          return [el("b", { "class": "mc-num" }, String(x.product_key || "").split("#")[0]), amount(x), cap(x.form), pk.length ? [pk.slice(0, 3).map(function (t) { return el("span", { "class": "mc-sl" }, t); }), pk.length > 3 ? fold("pk|" + x.product_key, T(N(pk.length - 3) + "개 더 보기", "Show " + N(pk.length - 3) + " more"), "", function () { return pk.slice(3).map(function (t) { return el("span", { "class": "mc-sl" }, t); }); }) : null] : null];
        })), p.products.length > step ? button("mc-more", T(N(p.products.length - step) + "개 더 보기", "Show " + N(p.products.length - step) + " more"), function () { open.ndc = true; keep = "ndc"; farView(p); }, "ndc") : null]) : null),
        el("aside", null, sec(T("허가사항", "Licence details"), facts([[us ? T("허가권자", "Applicant") : T("허가권자", "Marketing authorisation holder"), p.holder], [us ? T("허가번호", "Application number") : T("제품번호", "Product number"), permitNo(p)],
          [T("라벨 발행 회사", "Label issued by"), us && p.firm !== p.holder ? p.firm : ""], [T("허가일", us ? "Approved" : "Authorised"), p.approved], [T("판매 시작일", "Marketing start"), p.marketed], [T("투여경로", "Route"), routes.join(", ")], ["ATC", p.atc]])),
          src ? sec(T("원문", "Source"), src) : null))]);
  }
  // 해외 시그널 — 회수는 NDC·허가번호가 같은 제품에, 483·경고서한은 회사에, 수입경보는 시설에 잇는다
  function region(c) { try { return new Intl.DisplayNames([EN ? "en" : "ko"], { type: "region" }).of(c) || c; } catch (e) { return c; } }
  function siteAt(g) { var s = g.site_at; return [s.city, s.state, s.country && region(s.country)].filter(Boolean).join(", "); }
  // 회수는 허가번호로 이은 것이면 회수한 회사가 허가 회사와 다를 수 있어 회사 이름을 늘 적는다
  function abroadSub(g) {
    return (g.kind_code === "fda_recall" ? [g["class"], g.firm] : [g.firm !== g.title ? g.firm : "", siteAt(g), g.found ? T("공개된 지적 " + N(g.found) + "건", cnt(g.found, "published observation")) : ""]).filter(Boolean).join(", ") || null;
  }
  function abroadAt(g) { var n = g.hits.length; return n ? T("미국 품목 " + N(n) + "개", cnt(n, "US product")) : g.level === "site" ? T("시설 단위", "Site") : T("회사 단위", "Company"); }
  var BY = { ndc: "NDC", fei: "FEI", permit: T("허가번호", "Application number"), firm_name: T("회사명", "Company name"), site: T("회사명·주소", "Company name and address") };
  function abroadView(g) {
    var s = g.site_at, prods1 = g.hits.map(function (h) { return h.product; }), same = !g.fda || !s.fei ? [] : state.signals.filter(function (x) { return x !== g && x.fda && x.site_at.fei === s.fei; }).sort(newest);
    var src = el("a", { "class": "mc-lnk", href: g.url, target: "_blank", rel: "noopener noreferrer" }, T("원문", "Source"));
    put([upto(), el("header", { "class": "mc-top mc-sh" }, el("div", null, el("p", { "class": "mc-kind" }, tx(g, "kind")), h1(name3(g)), el("p", { "class": "mc-meta" }, el("span", null, tx(g, "src")), g.published ? el("time", { datetime: g.published }, g.published) : null, src))),
      g.reason ? el("p", { "class": "mc-sum" }, kor(g.reason)) : null, gaps(true),
      el("div", { "class": "mc-split" }, el("div", null,
        g.found || g.refs.length ? sec(g.found ? T("공개된 지적 " + N(g.found) + "건", cnt(g.found, "published observation")) : T("인용 조항", "Clauses cited"), g.refs.length ? el("ul", { "class": "mc-ig" }, g.refs.map(function (r) { return el("li", null, el("b", { "class": "mc-num" }, r)); })) : null) : null,
        prods1.length ? sec(T("미국 품목 " + N(prods1.length) + "개", cnt(prods1.length, "US product")), ftable("US", prods1))
          : g.items.length ? sec(T("회수 품목", "Recalled products"), table([T("제품명", "Product"), T("함량", "Strength")], g.items.map(function (p) { return [el("b", null, p.name), (p.strengths || []).map(D.strength).join(", ")]; }))) : null,
        g.lots ? sec(T("제조번호", "Lot numbers"), el("p", { "class": "mc-x mc-num mc-lots" }, g.lots)) : null,
        same.length ? sec(T("같은 시설의 FDA 문서", "Other FDA documents for this site"), lines(D.bundle(same).map(function (b) { b.sort = "fda"; return b; }))) : null),
        el("aside", null, sec(g.fda ? T("대상", "Subject") : T("회수", "Recall"), facts([[g.fda ? T("회사", "Company") : T("회수 회사", "Recalling company"), g.firm], [T("허가 회사", "Licence holder"), g.holder && g.holder !== g.firm ? g.holder : ""],
          [T("등급", "Class"), g["class"]], [T("회수번호", "Recall number"), g.fda ? "" : g.recall_no], [T("소재지", "Location"), siteAt(g)], [T("실사 종료일", "Inspection ended"), g.inspected], ["FEI", s.fei],
          [T("경보 번호", "Import alert"), g.alert_no], [T("등재 확인일", "Listed as of"), g.listed_as_of], [T("대조 기준", "Matched by"), BY[g.by]]]))))]);
  }

  // ── 시작 ──────────────────────────────────────────────────
  function loadRegistration() {
    var who = user; reg = "wait"; show();
    D.registration().then(function (r) {
      if (who !== user) return;
      company = r && r.company; reg = "ok";
      if (company) ask();   // 이미 등록한 회원이 로그인 전에 친 이름은 버린다
      // 다른 PC 에서 먼저 등록한 계정: 이 브라우저 칸이 계정과 같은 회사면 바로 비운다(옮길 것이 없다). 다른 회사면 첫 화면에 지우기만 보인다.
      var p = company && D.pending();
      if (p && p.id === company.id) D.dropLocal().catch(function () { /* 다음에 다시 비운다 */ });
      show();
    }, function () { if (who !== user) return; reg = "error"; show(); });
  }
  adopt();
  window.addEventListener("popstate", function () { fresh(); show(true); });
  D.onSession(function (u) {
    if (u && user && u.id === user.id) return;
    // 로그아웃하거나 계정이 바뀌면 앞사람의 화면과 기억을 먼저 비운다.
    if (user) { ask(); added = told1 = ""; }
    user = u; company = null; state = null; reg = "wait"; D.clear(); fresh();
    filter = blankFilter();
    view.textContent = ""; live.textContent = "";
    mail = {}; jumped = false; drawMail();
    if (u) { loadMail(); loadRegistration(); } else { mark(""); show(); }
  });
  if (user === undefined) show();
})();
