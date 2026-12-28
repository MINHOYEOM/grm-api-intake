/* 회원 마이페이지 — 회사 등록·제품·시그널 화면.
   자료는 GRM_MEMBER_DATA(member-company-data.js)로만 부른다. 글은 전부 textContent 로 넣는다.
   주소에는 화면 종류만 남기고(#product) 어느 제품·시그널인지는 history.state 에 둔다.
   기존 구역(저장·관심 업체·퀴즈)은 만들지 않고 탭 안으로 옮기기만 한다. */
(function () {
  "use strict";
  var D = window.GRM_MEMBER_DATA, main = document.getElementById("grm-me");
  if (!D || !main) return;
  var EN = document.documentElement.lang === "en";
  function T(ko, en) { return EN ? en : ko; }
  function N(n) { return Number(n).toLocaleString("en-US"); }
  function cnt(n, one) { return EN ? N(n) + " " + one + (n === 1 ? "" : "s") : N(n) + "개"; }
  var PAGE = 20, SOON = 90, HOT = 7;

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
  // 식약처 글은 국문 그대로다 — 영문 화면에서는 낭독기가 국문으로 읽게 표시한다.
  function ko(tag, cls, text) { return el(tag, { "class": cls, lang: EN && /[가-힣]/.test(text || "") ? "ko" : null }, text); }

  var DAY = 86400000;
  function today() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }
  function daysTo(d) { return Math.round((Date.parse(d) - Date.parse(today())) / DAY); }
  function dday(d) {
    var n = daysTo(d);
    if (n === 0) return T("오늘", "today");
    return n > 0 ? T(N(n) + "일 남음", N(n) + " days left") : T(N(-n) + "일 지남", N(-n) + " days ago");
  }
  function stamp(iso) {
    var t = Date.parse(iso || "");
    if (!t) return "";
    var s = new Date(t + 9 * 3600000).toISOString();
    return s.slice(0, 10) + " " + s.slice(11, 16) + (EN ? " KST" : "");
  }

  function pname(p) { return EN && p.name_en ? p.name_en : p.name; }
  function cname(c) { return (EN && c.name_en ? c.name_en : c.name).replace(/\s*(\(주\)|주식회사)\s*/g, " ").trim(); }
  function tx(o, k) { return (EN && o[k + "_en"]) || o[k] || ""; }
  var STATUS = { active: T("정상", "Active"), expired: T("유효기간 만료", "Expired"), withdrawn: T("취하·취소", "Withdrawn") };
  // 식약처가 정한 몇 가지 말만 영문으로 옮기고, 모르는 말은 원문 그대로 둔다.
  var WORD = { "전문의약품": "Prescription", "일반의약품": "OTC", "완제의약품": "Finished product", "원료의약품": "Drug substance", "허가": "Approved", "신고": "Notified" };
  function word(s) { return EN ? WORD[s] || s : s; }
  function kinds(p) { return [word(p.otc), word(p.form), word(p.permit_kind), p.exported ? T("수출용", "For export") : ""].filter(Boolean); }
  function pstatus(p) { return STATUS[p.status] || p.status_raw || T("상태 확인 필요", "Status to confirm"); }
  // 허가 자료의 영문 주성분은 이름만 나열돼 있다. 성분이 하나일 때만 짝이 확실하다.
  function ingr(p, name) { return EN && p && p.actives.length === 1 && p.actives_en.length === 1 && p.actives[0].name === name ? p.actives_en[0] : name; }

  // ── 화면 이동 ─────────────────────────────────────────────
  var TABS = [["signals", T("시그널", "Signals")], ["products", T("제품", "Products")], ["firms", T("관심 업체", "Watchlist")],
    ["saved", T("저장", "Saved")], ["quiz", T("퀴즈", "Quiz")]];
  var TAB_OF = { signals: "signals", signal: "signals", register: "signals", products: "products", product: "products", firms: "firms", saved: "saved", quiz: "quiz" };
  var user, company = null, reg = "wait", state = null, turn = 0;
  var filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE };
  var mail = {}, jumped = false, bell = el("section", { id: "alerts", "class": "mc-bell" }), lost = el("section");
  var root = el("div", { "class": "mc", id: "mc" }), nav = el("nav", { "class": "mc-tabs", "aria-label": T("마이페이지", "My page") });
  var view = el("div", { "class": "mc-view" }), live = el("p", { "class": "mc-sr", role: "status" });

  function here() {
    var v = location.hash.slice(1), s = (history.state && history.state.mc) || {};
    if (!TAB_OF[v]) return { v: "signals" };
    if ((v === "product" || v === "signal") && !s.id) return { v: v + "s" };
    return { v: v, id: s.id };
  }
  function go(v, id) {
    history.pushState({ mc: { id: id } }, "", "#" + v);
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
  var miss = el("p", { "class": "mc-err mc-lost" });   // 다른 화면으로 옮긴 뒤에 실패한 저장 — 다음 이동까지 보인다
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
    add(root, [nav, live, miss, view, list]);
    main.insertBefore(root, main.firstChild);
  }

  function drawTabs(on) {
    nav.textContent = "";
    TABS.forEach(function (t) {
      var a = link("mc-tab", t[0], null, t[1]);
      if (t[0] === on) a.setAttribute("aria-current", "page");
      nav.appendChild(a);
    });
  }

  // ── 상태 화면 ─────────────────────────────────────────────
  function waiting(mine) {
    var p = el("p", { "class": "mc-wait" }, T("불러오는 중", "Loading"));
    put(p);
    setTimeout(function () {
      if (mine === turn && p.isConnected) { p.textContent = T("응답이 늦어지고 있습니다", "This is taking longer than usual"); live.textContent = p.textContent; }
    }, 8000);
  }
  function failed(retry) {
    put([h1(T("자료를 불러오지 못했습니다", "Could not load the data")), button("mc-btn", T("다시 시도", "Try again"), retry), user ? bell : null]); jump();
    live.textContent = T("자료를 불러오지 못했습니다", "Could not load the data");
  }
  function guest() {
    put([h1(T("등록한 회사의 제품과 시그널", "Products and signals for your registered company")),
      el("div", { "class": "mc-acts" },
        button("mc-btn mc-pri", T("로그인", "Log in"), function () { if (window.GRM_AUTH && window.GRM_AUTH.open) window.GRM_AUTH.open(); }),
        button("mc-btn", T("회원가입", "Sign up"), function () { if (window.GRM_AUTH && window.GRM_AUTH.open) window.GRM_AUTH.open({ mode: "signup" }); }))]);
  }

  function show(moved) {
    var h = here(), mine = ++turn, tab = TAB_OF[h.v];
    drawTabs(tab);
    Object.keys(panels).forEach(function (k) { panels[k].hidden = k !== tab; });
    view.hidden = !!panels[tab];
    if (panels[tab]) { view.textContent = ""; settle(moved, panels[tab]); return; }
    if (user === undefined || (user && reg === "wait")) { waiting(mine); return; }
    if (!user) { guest(); settle(moved, view); return; }
    if (reg === "error") { failed(loadRegistration); return; }
    if (!company || h.v === "register") { register(); settle(moved, view); return; }
    waiting(mine);
    D.load(company).then(function (s) {
      if (mine !== turn) return;
      state = s;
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
    var who = user;
    mail = {}; drawMail();
    D.alerts().then(function (d) {
      if (who !== user) return;
      mail.d = d; drawMail();
      var b = document.getElementById("mc-mail");
      if (b && !b.dataset.set) b.checked = d.enabled;
    }, function () { if (who === user) { mail.d = null; drawMail(); } });
  }
  function setMail(on) {
    var who = user;
    mail.busy = true; mail.err = ""; drawMail(); live.textContent = T("저장 중", "Saving");
    return D.setAlerts(on, EN ? "en" : "ko").then(function (d) {
      if (who !== user) return;
      mail = { d: d }; live.textContent = on ? T("알림 메일을 켰습니다", "Email alerts are on") : T("알림 메일을 껐습니다", "Email alerts are off"); drawMail();
    }, function (e) {
      if (who === user) {
        mail.busy = false;
        mail.err = e && e.blocked ? T("수신 거부한 주소라 켤 수 없습니다", "This address has unsubscribed, so alerts cannot be turned on")
          : on ? T("알림 메일을 켜지 못했습니다", "Could not turn on email alerts") : T("알림 메일을 끄지 못했습니다", "Could not turn off email alerts");
        live.textContent = mail.err; drawMail();
      }
      throw e;
    });
  }
  var LOST = { late: T("지난 기한", "Past deadline"), due7: T("기한 7일 전", "7 days before deadline"), due30: T("기한 30일 전", "30 days before deadline"),
    due90: T("기한 90일 전", "90 days before deadline"), "new": T("새 시그널", "New signal") };
  function drawMail() {
    var d = mail.d, had = bell.contains(document.activeElement);
    bell.textContent = ""; lost.textContent = "";
    var act = function (k, text, fn) { return button("mc-btn", text, fn, k); }, b = null;
    if (d === null) b = act("mail", T("다시 시도", "Try again"), loadMail);
    else if (d) b = act("mail", mail.busy ? T("저장 중", "Saving") : d.enabled ? T("알림 메일 끄기", "Turn off email alerts") : T("알림 메일 켜기", "Turn on email alerts"),
      function () { if (!mail.busy) setMail(!d.enabled).catch(function () { /* 화면에 이미 알렸다 */ }); });
    add(bell, [el("h2", { tabindex: "-1" }, T("알림 메일", "Email alerts")),
      d === undefined ? el("p", { "class": "mc-wait" }, T("불러오는 중", "Loading")) : d === null ? el("p", null, T("알림 메일 상태를 확인하지 못했습니다", "Could not check email alerts"))
        : facts([[T("받는 주소", "Sent to"), user && user.email], [T("상태", "Status"), !d.enabled ? T("꺼짐", "Off") : d.reason === "bounce" ? T("반송", "Bounced") : d.reason === "unsubscribed" ? T("수신 거부한 주소", "Unsubscribed address") : T("켜짐", "On")],
          [T("마지막 도착", "Last delivered"), d.last_ok], [T("보내는 날", "Sent on"), T("새 시그널이 나온 날, 기한 90일·30일·7일 전, 기한이 지난 날", "New signals; 90, 30 and 7 days before a deadline; when a deadline passes")]]),
      b, mail.err ? el("p", { "class": "mc-err" }, mail.err) : null]);
    if (had && b) b.focus({ preventScroll: true });
    if (!d || !d.enabled || !d.reason || !d.lost_count) return;
    var rows = (d.lost || []).reduce(function (a, x) { return a.concat((x.items || []).map(function (i) { return [x.day, i]; })); }, []), bounce = d.reason === "bounce";
    add(lost, [el("h2", null, bounce ? T("알림 메일 반송", "Email alerts bounced") : T("알림 메일이 닿지 않음", "Email alerts not delivered")),
      el("div", { "class": "mc-nn" }, el("b", null, bounce ? T(d.lost_since + "부터 알림 메일 " + N(d.lost_count) + "건 반송", cnt(d.lost_count, "alert") + " bounced since " + d.lost_since)
        : T(d.lost_since + "부터 알림 메일 " + N(d.lost_count) + "건 닿지 않음, 수신 거부한 주소", cnt(d.lost_count, "alert") + " not delivered since " + d.lost_since + ": unsubscribed address")),
        d.last_ok ? el("span", { "class": "mc-sub" }, T("마지막 도착 ", "Last delivered ") + d.last_ok) : null),
      rows.length ? [el("h3", { "class": "mc-lost-h" }, T("메일로 받지 못한 알림", "Alerts you did not receive")), el("ul", { "class": "mc-lines" }, rows.slice(0, 10).map(function (r) {
        var i = r[1], has = state && state.signals.some(function (s) { return s.id === i.signal; }), name = tx(i, "title") || T("지워진 시그널", "Removed signal");
        return el("li", null, el("time", { datetime: r[0] }, r[0]), has ? el("div", null, link("mc-p", "signal", i.signal, name, "lost|" + r[0] + i.signal + i.kind)) : ko("div", "", name), el("span", { "class": "mc-sub" }, LOST[i.kind] || ""));
      })), rows.length > 10 ? el("p", { "class": "mc-sub" }, T("외 " + N(rows.length - 10) + "건", N(rows.length - 10) + " more")) : null] : null]);
  }
  // 메일의 '알림 메일 끄기'는 #alerts 로 온다.
  function jump() {
    if (location.hash !== "#alerts" || jumped || !view.contains(bell)) return;
    jumped = true; bell.scrollIntoView(); bell.querySelector("h2").focus({ preventScroll: true });
  }

  // ── 회사 등록 ─────────────────────────────────────────────
  function register() {
    var mine = turn, want = null, seq = 0, timer, list = el("div", { "class": "mc-opts" }), side = el("div", { "class": "mc-side" });
    var input = el("input", { id: "mc-co", type: "search", autocomplete: "off", spellcheck: "false", maxlength: "80", on: { input: function () {
      clearTimeout(timer); timer = setTimeout(find, 250);
    } } });
    function find() {
      var n = ++seq, q = input.value.trim();
      if (q.length < 2) { list.textContent = ""; live.textContent = ""; return; }
      D.searchCompanies(q).then(function (rows) {
        if (n !== seq || mine !== turn) return;
        list.textContent = "";
        live.textContent = rows.length ? T("후보 " + rows.length + "곳", rows.length + " matches") : T("찾은 회사 없음", "No company found");
        if (!rows.length) { list.appendChild(el("p", { "class": "mc-none" }, live.textContent)); return; }
        rows.forEach(function (c) {
          var b = el("button", { type: "button", "class": "mc-opt", "aria-pressed": "false", on: { click: function () {
            [].forEach.call(list.children, function (x) { x.setAttribute("aria-pressed", String(x === b)); });
            pick(c);
          } } },
            el("b", null, cname(c)), el("span", { "class": "mc-num" }, T("허가 제품 " + N(c.total) + "개", cnt(c.total, "licensed product"))),
            c.former.length ? ko("small", "", T("이전 이름 ", "Formerly ") + c.former.join(", ")) : null,
            c.entps.length > 1 ? ko("small", "", c.entps.map(function (e) { return e.name; }).join(", ")) : null,
            c.reps.length ? el("small", null, c.reps.slice(0, 2).map(pname).join(", ")) : null);
          list.appendChild(b);
        });
      }).catch(function () {
        if (n !== seq || mine !== turn) return;
        list.textContent = "";
        add(list, [el("p", { "class": "mc-none" }, T("회사를 찾지 못했습니다. 응답 오류", "Search failed")), button("mc-lnk", T("다시 시도", "Try again"), find)]);
      });
    }
    var chosen = 0;
    function pick(c) {
      var n = ++chosen;
      side.textContent = ""; add(side, el("p", { "class": "mc-wait" }, T("불러오는 중", "Loading")));
      D.load(c).then(function (s) {
        if (n !== chosen || mine !== turn) return;
        var a = s.products.filter(function (p) { return p.status === "active"; }).length;
        var sigs = groups(s).open.slice(0, 4);
        var err = el("p", { "class": "mc-err", role: "alert" });
        var ok = button("mc-btn mc-pri mc-wide", T(cname(c) + " 등록", "Register " + cname(c)), function () {
          var on = box.checked, was = mail.d ? mail.d.enabled : null, who = user;
          ok.disabled = box.disabled = true; err.textContent = "";
          D.register(c.id).then(function (r) {
            if (who !== user) return;
            company = r.company; reg = "ok"; filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE };
            // 알림은 등록이 끝난 뒤, 지금과 다를 때만 바꾼다. 실패해도 등록은 그대로다.
            return ((was === null ? on : on !== was) ? setMail(on) : Promise.resolve()).then(function () { return ""; }, function () { return mail.err; }).then(function (bad) {
              if (mine === turn) go("signals");
              if (bad && who === user) miss.textContent = live.textContent = bad;
            });
          }).catch(function () { ok.disabled = box.disabled = false; err.textContent = T("등록하지 못했습니다", "Could not register"); });
        });
        var box = el("input", { id: "mc-mail", type: "checkbox", "data-set": want === null ? null : "1", on: { change: function () { want = box.checked; box.dataset.set = "1"; } } });
        box.checked = want === null ? !!(mail.d && mail.d.enabled) : want;
        side.textContent = "";
        add(side, el("section", { "class": "mc-card" }, el("h2", null, cname(c)),
          facts([[T("정상 제품", "Active products"), N(a)], [T("만료·취하 제품", "Expired or withdrawn"), N(s.products.length - a)],
            s.products.length < s.total ? [T("불러온 제품", "Loaded"), N(s.products.length) + " / " + N(s.total)] : null,
            [T("업체허가번호", "Company licence no."), c.entps.map(function (e) { return e.no; }).filter(function (n) { return n !== "-"; }).join(", ")]]),
          sigs.length ? [el("h3", null, T("바로 확인할 시그널", "Signals to check")), el("ul", { "class": "mc-mini" }, sigs.map(function (g) {
            return el("li", null, el("b", null, tx(g, "title")), el("span", null, cnt((g.hits.length ? g.hits : g.ended).length, "product")));
          }))] : null, el("label", { "class": "mc-chk" }, box, el("span", null, T("기한·새 시그널 알림 메일 받기", "Email me about deadlines and new signals"))), ok, err));
      }).catch(function () {
        if (n !== chosen || mine !== turn) return;
        side.textContent = "";
        add(side, [el("p", { "class": "mc-none" }, T("제품을 불러오지 못했습니다", "Could not load products")), button("mc-btn", T("다시 시도", "Try again"), function () { pick(c); })]);
      });
    }
    var off = null;
    if (company) {
      off = button("mc-lnk", T("등록 해제", "Remove registration"), function () {
        if (!off.dataset.sure) { off.dataset.sure = "1"; off.textContent = T(cname(company) + " 등록과 확인함 기록, 알림 메일 설정 지우기", "Delete " + cname(company) + ", check marks and email alert settings"); return; }
        off.disabled = true;
        D.unregister().then(function () { company = null; state = null; loadMail(); if (mine === turn) go("signals"); })
          .catch(function () { off.disabled = false; delete off.dataset.sure; off.textContent = T("해제하지 못했습니다. 다시 시도", "Could not remove. Try again"); });
      });
    }
    put([h1(company ? T("회사 바꾸기", "Change company") : T("회사 등록", "Register a company")), el("p", { "class": "mc-meta" }, el("span", null, T("본인만 볼 수 있음", "Visible only to you"))),
      el("div", { "class": "mc-reg" }, el("div", null, el("label", { "class": "mc-lab", "for": "mc-co" }, T("회사 이름", "Company name")), input, list), side), off ? el("div", { "class": "mc-end" }, off) : null]);
  }
  function facts(rows) {
    return el("dl", { "class": "mc-facts" }, rows.filter(function (r) { return r && r[1]; }).map(function (r) {
      return el("div", null, ko("dt", null, r[0]), r[1].nodeType ? el("dd", null, r[1]) : ko("dd", "", r[1]));
    }));
  }

  // ── 시그널 첫 화면 ────────────────────────────────────────
  function past(d) { return daysTo(d) < 0; }
  function newest(a, b) { return (a.published || "") < (b.published || "") ? 1 : -1; }
  function every(g) { return g.plan.tracks.reduce(function (l, t) { return l.concat(t.stages.map(function (x) { return { t: t, x: x }; })); }, []); }
  function lastDue(g) { return every(g).map(function (r) { return r.x.due || ""; }).sort().pop() || ""; }
  // 만료·취하 제품에만 걸린 것은 rest 로 뺀다. 회수·처분은 그래도 앞에 둔다.
  function kindOf(x) { return !x.hits.length && !x.own ? "rest" : x.ref ? "cases" : x.own ? "own" : x.stages ? "term" : "regs"; }
  function groups(s) {
    var g = { own: [], term: [], regs: [], cases: [], rest: [], seen: [] };
    s.signals.forEach(function (x) {
      g[(x.id in held ? held[x.id] : x.checked) ? "seen" : kindOf(x)].push(x);   // 방금 누른 줄은 이 화면을 떠날 때까지 제자리에 둔다
    });
    [g.own, g.cases, g.rest, g.seen].forEach(function (l) { l.sort(newest); });
    g.regs.sort(function (a, b) { return (a.due || "9") < (b.due || "9") ? -1 : 1; });
    // 다가오는 기한이 이른 순, 날짜가 모두 지난 공고는 그 뒤에 최근 것부터
    g.term.sort(function (a, b) {
      var x = a.plan.next_due, y = b.plan.next_due;
      return x && y ? (x < y ? -1 : x > y ? 1 : 0) : x ? -1 : y ? 1 : lastDue(a) < lastDue(b) ? 1 : -1;
    });
    g.open = g.own.concat(g.term, g.regs, g.cases);
    return g;
  }
  // 빠진 자료는 숫자와 같은 자리에서 밝힌다 — '없음'으로 읽히지 않게.
  function gaps(g) {
    var out = [], blank = g ? g.blank.length : state.blank;
    if (state.products.length < state.total) out.push(T("전체 " + N(state.total) + "개 중 " + N(state.products.length) + "개만 불러옴", "Only " + N(state.products.length) + " of " + N(state.total) + " products loaded"));
    state.sources.forEach(function (s) {
      if (!s.stale) return;
      out.push(tx(s, "name") + T(" 새 자료 확인하지 못함", ": not checked") + (s.ok_at ? T(", 마지막 확인 ", ", last checked ") + stamp(s.ok_at) : ""));
    });
    if (!state.sources.length) out.push(T("시그널 확인하지 못함", "Signals not checked"));
    if (g && g.unlinked) out.push(T("제품과 잇지 못한 공고 대상 " + N(g.unlinked) + "개", cnt(g.unlinked, "listed item") + " in the notice could not be matched to a product"));
    if (blank) out.push([T("첨가제 자료가 없는 제품 " + N(blank) + "개, 첨가제 시그널 확인하지 못함 ", cnt(blank, "product") + " with no excipient data: excipient signals not checked "),
      button("mc-lnk", T("제품 보기", "View"), function () { filter = { q: "", ex: "-", st: "active", sort: "name", n: PAGE }; go("products"); })]);
    return out.length ? el("ul", { "class": "mc-gaps" }, out.map(function (t) { return el("li", null, t); })) : null;
  }
  function head(nums) {
    var act = state.products.filter(function (p) { return p.status === "active"; }).length;
    return [el("header", { "class": "mc-top" }, el("div", null, ko("h1", null, cname(company)),
      el("p", { "class": "mc-meta" }, link("mc-lnk", "products", null, T("정상 제품 " + N(act) + "개", cnt(act, "active product") + " licensed in Korea")),
        state.stale ? null : el("span", null, T("", "Checked ") + stamp(state.checked) + T(" 확인", "")),
        el("span", null, T("본인만 볼 수 있음", "Visible only to you")), link("mc-lnk", "register", null, T("회사 바꾸기", "Change company")))), nums), gaps()];
  }
  function none(t) { return el("div", { "class": "mc-nn" }, el("b", null, t)); }
  function fold(k, title, sub, body) {
    return el("details", { "class": "mc-fold", open: !!open[k], on: { toggle: function (e) { open[k] = e.currentTarget.open; } } },
      el("summary", { "data-k": "fold|" + k }, el("span", null, title, sub ? [" ", el("span", { "class": "mc-sub" }, sub)] : null)), body);
  }
  function home() {
    var g = groups(state), todo = { own: 0, term: 0, regs: 0, cases: 0, rest: 0 }, soon = 0;
    // 위쪽 숫자는 줄이 놓인 자리가 아니라 저장된 '확인함'으로 센다.
    state.signals.forEach(function (x) {
      if (x.checked) return;
      var k = kindOf(x); todo[k]++;
      if ((k === "term" || k === "regs") && x.plan.next_due && daysTo(x.plan.next_due) <= SOON) soon++;
    });
    var tiles = [[todo.own, T("회수·처분", "Recalls and actions"), true], [soon, T(SOON + "일 안 기한", "Due in " + SOON + " days")],
      [todo.regs, T("원료 규제", "Ingredient rules")], [todo.cases, T("다른 회사 사례", "Cases elsewhere")]];
    var nums = el("dl", { "class": "mc-nums" }, tiles.filter(function (x) { return x[0] || !x[2]; }).map(function (x) {
      return el("div", { "class": x[2] ? "mc-hot" : null }, el("dt", null, x[1]), el("dd", null, N(x[0])));
    }));
    var out = [head(state.products.length ? nums : null)];
    drawMail(); out.push(lost);
    if (!state.products.length) { put(out.concat(el("p", { "class": "mc-empty" }, T("식약처 허가 제품 없음", "No products licensed by MFDS")), bell)); return; }
    var unsure = state.sources.length ? "" : T("시그널 확인하지 못함", "Signals not checked");
    function part(k, title, list, empty) {
      if (!list.length && !empty) return;
      var few = open[k] ? list : list.slice(0, 5);
      out.push(el("h2", null, title), list.length ? el("div", { "class": "mc-cards" }, few.map(card)) : none(empty),
        list.length > few.length ? button("mc-lnk mc-all", T(N(list.length - few.length) + "건 더 보기", N(list.length - few.length) + " more"), function () { open[k] = true; redraw(); }, "more|" + k, title + ", " + T(N(list.length - few.length) + "건 더 보기", N(list.length - few.length) + " more")) : null);
    }
    part("own", T("회사와 등록 제품의 회수·처분", "Recalls and actions on your company and products"), g.own);
    part("term", T("제출 기한", "Submission deadlines"), g.term, unsure || T("확인한 공고에서 걸리는 기한 없음", "No deadlines in the notices checked"));
    part("regs", T("원료 규제", "Ingredient rules"), g.regs, unsure || T("확인한 자료에서 걸리는 규제 없음", "No rules matched in the sources checked"));
    part("cases", T("다른 회사 사례", "Cases at other companies"), g.cases);
    if (g.rest.length) out.push(fold("rest", T("만료·취하 제품의 시그널 " + N(g.rest.length) + "건", cnt(g.rest.length, "signal") + " on expired or withdrawn products"), "", el("div", { "class": "mc-cards" }, g.rest.map(card))));
    if (g.seen.length) out.push(fold("seen", T("확인함 " + N(g.seen.length) + "건", N(g.seen.length) + " checked"), "", el("div", { "class": "mc-cards" }, g.seen.map(card))));
    out.push(coverage(), bell);
    put(out);
  }
  // 시그널 한 줄 — 날짜, 무엇인지, 어느 제품인지, 기한. 누를 것은 '확인함' 하나다.
  function card(g) {
    var p = g.plan, all = g.hits.length ? g.hits : g.ended, day, sub, hot = p.next_due && daysTo(p.next_due) <= HOT;
    if (g.stages) { day = p.next_due || lastDue(g); sub = p.next_due ? dday(p.next_due) : day ? T("지난 기한", "Past deadline") : ""; }
    else if (g.due) { day = g.due; sub = [tx(g, "due_label"), dday(g.due)].filter(Boolean).join(", "); }
    else { day = g.published; sub = day ? (daysTo(day) === 0 ? T("오늘 공개", "Published today") : T(N(-daysTo(day)) + "일 전 공개", "Published " + N(-daysTo(day)) + " days ago")) : ""; }
    return el("article", { "class": "mc-k" + (hot && !g.checked ? " mc-k-hot" : "") }, el("div", { "class": "mc-k-d" }, day ? el("b", null, el("time", { datetime: day }, day)) : null, el("span", null, sub)),
      el("div", { "class": "mc-k-b" }, el("h3", null, link("", "signal", g.id, tx(g, "title"), "open|" + g.id)), el("p", { "class": "mc-sub" }, tx(g, "src"), " ", original(g)),
        tx(g, "summary") ? el("p", { "class": "mc-k-x" }, tx(g, "summary")) : null,
        el("div", { "class": g.stages ? "mc-k-two" : null }, prods(g, all), g.stages ? el("div", null, el("h4", null, dueName(g)), dues(g)) : null)),
      check(g));
  }
  function original(g) {
    return /^https:\/\//.test(g.url || "") ? el("a", { "class": "mc-lnk", href: g.url, target: "_blank", rel: "noopener noreferrer", "aria-label": tx(g, "src") + ", " + T("원문", "source") }, T("원문", /[가-힣]/.test(g.src || "") ? "Source (Korean)" : "Source")) : null;
  }
  // 이어진 까닭 — 허가 자료와 공고에 적힌 대로만.
  function why(h) {
    if (h.field === "product") return "";
    if (h.field === "name") return T("제품명과 업체명으로 맞춤", "Matched by product and company name");
    var t = h.field === "active" ? ingr(h.product, h.text) : h.text;
    return t + (h.grade === "listed" ? T(", 공지에 적힌 등급", ", grade named in the notice") : h.grade === "blank" ? T(", 등급 표기 없음", ", grade not stated") : "");
  }
  function reason(h) { var t = why(h); return t ? ko("span", "mc-sub" + (h.grade === "listed" ? " mc-cut" : ""), t) : null; }
  function gone(h) { return h.product.status === "active" ? null : el("span", { "class": "mc-sub" }, pstatus(h.product) + (h.product.ended ? " " + h.product.ended : "")); }
  function prods(g, all) {
    var first = why(all[0]), same = first && all.every(function (h) { return why(h) === first; }) && (all[0].field === "active" || all[0].field === "excipient");
    var li = function (h) { return el("li", null, link("mc-p", "product", h.seq, pname(h.product)), same ? null : reason(h), gone(h)); };
    var few = all.length > 5 ? all.slice(0, 4) : all, rest = all.slice(few.length);
    return el("div", { "class": "mc-k-p" }, el("h4", null, T("제품 " + N(all.length) + "개", cnt(all.length, "product")), same ? [T(", 허가 표기 ", ", on licence: "), ko("span", "", first)] : null),
      el("ul", { "class": "mc-ps" }, few.map(li)), rest.length ? fold("p|" + g.id, T("제품 " + N(rest.length) + "개 더 보기", cnt(rest.length, "more product")), "", el("ul", { "class": "mc-ps" }, rest.map(li))) : null);
  }
  // 기한표 — 갈래마다 날짜가 달라도 모두 보인다. 지난 것은 날짜가 지났다는 사실만 적는다(냈는지는 모른다).
  function dueName(g) { return g.plan.tracks.some(function (t) { return t.label; }) ? T("종류별 기한", "Deadlines by type") : T("기한", "Deadlines"); }
  function dueRow(r) {
    var x = r.x;
    return el("li", null, el("span", null, tx(r.t, "label") ? el("b", null, tx(r.t, "label")) : null, el("span", null, tx(x, "label"))),
      !x.due ? el("span", { "class": "mc-gone" }, tx(x, "due_text") || T("날짜 없음", "No date given"))
        : x.passed ? el("span", { "class": "mc-gone" }, T("기한 ", "Deadline "), el("time", { datetime: x.due }, x.due), T(" 지남", " passed"))
          : el("span", null, el("time", { datetime: x.due }, x.due), " ", el("small", null, dday(x.due))));
  }
  function byDate(a, b) { var x = a.x.due || "9", y = b.x.due || "9"; return x < y ? -1 : x > y ? 1 : 0; }
  function dues(g, whole) {
    var all = every(g).sort(byDate), old = all.filter(function (r) { return r.x.passed; }), now = all.filter(function (r) { return !r.x.passed; });
    var list = function (l) { return el("ul", { "class": "mc-dt" }, l.map(dueRow)); };
    if (whole || !now.length || !old.length) return list(all);
    var days = old.map(function (r) { return r.x.due; }).filter(function (d, i, l) { return l.indexOf(d) === i; });
    return [list(now), fold("d|" + g.id, T("지난 기한 " + N(old.length) + "건", cnt(old.length, "past deadline")), days.join(", "), list(old))];
  }
  function coverage() {
    var ok = state.sources.filter(function (s) { return !s.stale; }), off = state.sources.filter(function (s) { return s.stale; });
    var row = function (t, r) { return el("li", null, el("b", null, t), r ? el("span", null, r) : null); };
    return [el("h2", null, T("확인 범위", "Coverage")), el("div", { "class": "mc-two mc-cover" },
      el("div", null, el("h3", null, T("확인한 자료", "Checked")), el("ul", null, ok.length ? ok.map(function (s) { return row(tx(s, "name"), stamp(s.ok_at)); }) : row(T("없음", "None")))),
      el("div", null, el("h3", null, T("확인하지 못한 항목", "Not checked")), el("ul", null, off.map(function (s) { return row(tx(s, "name"), s.ok_at ? T("마지막 확인 ", "Last checked ") + stamp(s.ok_at) : ""); }),
        [T("확인한 공고 밖의 재평가 공고", "Re-evaluation notices beyond those checked"), T("업체에 직접 온 공문", "Letters sent directly to the company"), T("품목허가 갱신 기한", "Licence renewal dates"),
          T("원료 제조소", "Drug substance manufacturers"), T("첨가제 규격", "Excipient standards"), T("해외 허가 여부", "Licences outside Korea")].map(function (t) { return row(t); }))))];
  }

  // ── 확인함 ────────────────────────────────────────────────
  // saving = 시그널마다 지금 상태(ing·no). 화면의 표시와 숫자는 저장이 끝난 자료(state)로만 바뀐다.
  // held = 이 화면에서 누른 줄이 있던 자리(앞 목록 false, 확인함 목록 true).
  var saving = {}, held = {}, open = {}, shown = null;
  function fresh() { saving = {}; held = {}; open = {}; miss.textContent = ""; }
  function check(g) {
    var st = saving[g.id], k = "ok|" + g.id;
    return el("div", { "class": "mc-okw" }, el("button", { type: "button", "class": "mc-ok", "data-k": k, "aria-pressed": String(g.checked), "aria-busy": st === "ing" ? "true" : null, "aria-label": tx(g, "title") + ", " + T("확인함", "Checked"),
      on: { click: function () { if (saving[g.id] !== "ing") save(g); } } }, st === "ing" ? T("저장 중", "Saving") : T("확인함", "Checked")),
      st === "no" ? el("span", { "class": "mc-err" }, T("저장하지 못했습니다", "Not saved")) : null);
  }
  function save(g) {
    var on = !g.checked, mine = saving, who = user;
    if (!(g.id in held)) held[g.id] = g.checked;
    mine[g.id] = "ing"; live.textContent = T("저장 중", "Saving"); redraw();
    D.check(state, g.id, on).then(function () {
      if (who !== user) return;
      delete mine[g.id]; live.textContent = on ? T("확인함으로 저장했습니다", "Marked as checked") : T("확인함을 되돌렸습니다", "Check mark removed"); redraw();
    }, function () {
      if (who !== user) return;
      mine[g.id] = "no"; live.textContent = T("저장하지 못했습니다", "Not saved");
      if (mine !== saving) miss.textContent = live.textContent = T("저장하지 못함: ", "Not saved: ") + tx(g, "title");
      redraw();
    });
  }
  function redraw() { var h = here(); if (!state) return; if (h.v === "signal") signal(h.id); else if (h.v === "product") { if (shown && shown.seq === h.id) productView(shown.p); } else if (h.v === "signals") home(); }

  // ── 시그널 한 건 ──────────────────────────────────────────
  function crumb(v, label) { return el("p", { "class": "mc-crumb" }, link("", v, null, label)); }
  function signal(id) {
    if (!state) return;
    var g = state.signals.filter(function (x) { return x.id === id; })[0];
    if (!g) { put([crumb("signals", TABS[0][1]), h1(T("시그널을 찾지 못했습니다", "Signal not found"))]); return; }
    function line(h) {
      return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), reason(h)), el("span", { "class": "mc-num" }, h.seq), el("span", null, pstatus(h.product) + (h.product.ended ? " " + h.product.ended : "")));
    }
    put([crumb("signals", TABS[0][1]), el("header", { "class": "mc-top" }, el("div", null, el("p", { "class": "mc-kind" }, tx(g, "kind")), h1(tx(g, "title")),
      el("p", { "class": "mc-meta" }, el("span", null, tx(g, "src")), g.published ? el("time", { datetime: g.published }, g.published) : null, original(g)),
      g.due && !g.stages ? el("p", { "class": "mc-date" }, el("b", null, g.due), " " + [tx(g, "due_label"), dday(g.due)].filter(Boolean).join(", ")) : null), check(g)),
      tx(g, "summary") ? el("p", { "class": "mc-sum" }, tx(g, "summary")) : null, gaps(g),
      el("div", { "class": "mc-split" }, el("div", null,
        g.stages ? el("section", null, el("h2", null, dueName(g)), dues(g, true)) : null,
        g.hits.length ? el("section", null, el("h2", null, T("제품 " + N(g.hits.length) + "개", cnt(g.hits.length, "product"))), el("ul", { "class": "mc-hits" }, g.hits.map(line))) : null,
        g.ended.length ? el("section", null, el("h2", null, T("만료·취하 제품 " + N(g.ended.length) + "개", cnt(g.ended.length, "expired or withdrawn product"))), el("ul", { "class": "mc-hits" }, g.ended.map(line))) : null,
        (g.steps || []).length ? el("section", null, el("div", { "class": "mc-hd" }, el("h2", null, T("할 일", "Actions")), el("span", { "class": "mc-sub" }, tx(g, "steps_for"))), el("ol", { "class": "mc-steps" }, g.steps.map(function (s) { return el("li", null, tx(s, "text")); }))) : null),
        el("aside", null, el("h2", null, T("근거", "Basis")), el("ul", { "class": "mc-refs" }, (g.refs || [{ text: g.title, text_en: g.title_en, org: g.src, org_en: g.src_en, date: g.published, url: g.url }]).map(function (r) {
          return el("li", null, el("b", null, tx(r, "org")), el("div", null, tx(r, "text"), r.date ? el("span", { "class": "mc-sub" }, r.date) : null),
            /^https:\/\//.test(r.url || "") ? el("a", { "class": "mc-lnk", href: r.url, target: "_blank", rel: "noopener noreferrer" }, T("원문 보기", "Source")) : null);
        }))))]);
  }

  // ── 제품 목록 ─────────────────────────────────────────────
  function norm(s) { return String(s).normalize("NFKC").toLowerCase().replace(/[\s()·\-]/g, ""); }
  function hay(p) {
    return p.hay || (p.hay = [p.name, p.name_en, p.seq].concat(p.actives_en, p.actives.map(function (i) { return i.name; }), p.excipients.map(function (i) { return i.name; })).map(norm).join("\n"));
  }
  // 회사·제품에 난 것, 기한, 규제, 다른 회사 사례 순. 확인함은 맨 뒤로 보낸다.
  function rankOf(x) { var g = x.sig; return g.checked ? 4 : g.ref ? 3 : g.own ? 0 : g.stages ? 1 : 2; }
  function sigs(p) { return (state.bySeq[p.seq] || []).map(function (x, i) { return [x, i]; }).sort(function (a, b) { return rankOf(a[0]) - rankOf(b[0]) || a[1] - b[1]; }).map(function (x) { return x[0]; }); }
  function products() {
    var all = state.products, count = { active: 0, expired: 0, withdrawn: 0, unknown: 0 }, ex = {};
    all.forEach(function (p) { count[p.status]++; p.excipients.forEach(function (i) { ex[i.name] = (ex[i.name] || 0) + 1; }); });
    var lab = [T("제품", "Product"), T("주성분", "Active ingredient"), T("허가", "Licence"), T("시그널", "Signals")];
    var heads = el("div", { "class": "mc-lh", "aria-hidden": "true" }, lab.map(function (t) { return el("span", null, t); }));
    var body = el("ul", { "class": "mc-list" }), foot = el("div", { "class": "mc-page" }), res = el("p", { "class": "mc-sub mc-res" });
    function rank(p) { return sigs(p).length ? rankOf(sigs(p)[0]) : 9; }
    function draw(focusAt) {
      var words = filter.q.split(/\s+/).map(norm).filter(Boolean);
      var list = all.filter(function (p) {
        if (filter.st && p.status !== filter.st) return false;
        if (filter.ex === "-" ? p.excipients_known : filter.ex && !p.excipients.some(function (i) { return i.name === filter.ex; })) return false;
        return words.every(function (w) { return hay(p).indexOf(w) >= 0; });
      });
      list.sort(function (a, b) { return (filter.sort === "signal" ? rank(a) - rank(b) : 0) || pname(a).localeCompare(pname(b), EN ? "en" : "ko", { numeric: true }); });
      body.textContent = ""; foot.textContent = "";
      res.textContent = list.length ? cnt(list.length, "product") : "";
      live.textContent = list.length ? res.textContent : T("찾은 제품 없음", "No products found");
      if (!list.length) add(body, el("li", { "class": "mc-empty" }, live.textContent));
      list.slice(0, filter.n).forEach(function (p) {
        add(body, el("li", null, el("div", null, link("mc-p", "product", p.seq, pname(p), "p|" + p.seq), EN && p.name_en ? ko("span", "mc-sub", p.name) : null, el("span", { "class": "mc-sub mc-num" }, p.seq), p.status === "active" ? null : el("span", { "class": "mc-sub" }, pstatus(p) + (p.ended ? " " + p.ended : ""))),
          ko("div", "", EN && p.actives_en.length ? p.actives_en.join(", ") : p.actives.map(function (i) { return i.name; }).join(", ") || T("주성분 확인 필요", "Active ingredient to confirm")),
          el("div", { "class": "mc-pm" }, ko("span", "", kinds(p).join(" · ")),
            p.permit_date ? el("span", { "class": "mc-sub" }, T("허가 ", "Licensed ") + p.permit_date) : null,
            p.change_date ? el("span", { "class": "mc-sub" }, T("변경 ", "Changed ") + p.change_date) : null),
          el("div", null, sigs(p).map(function (x) { return el("div", { "class": "mc-s" }, tx(x.sig, "title"), el("span", { "class": "mc-sub" }, [x.sig.plan.next_due ? T("기한 ", "Due ") + x.sig.plan.next_due : tx(x.sig, "src"), x.sig.checked ? T("확인함", "Checked") : ""].filter(Boolean).join(", "))); }))));
      });
      if (list.length > filter.n) add(foot, [el("span", null, N(filter.n) + " / " + N(list.length)), button("mc-btn", T(Math.min(PAGE, list.length - filter.n) + "개 더 보기", "Show " + Math.min(PAGE, list.length - filter.n) + " more"), function () { var at = filter.n; filter.n += PAGE; draw(at); })]);
      if (focusAt != null && body.children[focusAt]) body.children[focusAt].querySelector("a").focus();
    }
    function sel(name, label, opts) {
      return el("select", { "aria-label": label, on: { change: function (e) { filter[name] = e.target.value; filter.n = PAGE; draw(); } } }, opts.map(function (o) {
        return el("option", { value: o[0], selected: filter[name] === o[0], lang: EN && /[가-힣]/.test(o[1]) ? "ko" : null }, o[1]);
      }));
    }
    var timer, q = el("input", { type: "search", "aria-label": T("제품 이름이나 원료 찾기", "Search products or ingredients"), placeholder: T("제품 이름이나 원료 찾기", "Search products or ingredients"), autocomplete: "off", spellcheck: "false", maxlength: "80",
      on: { input: function () { clearTimeout(timer); timer = setTimeout(function () { filter.q = q.value; filter.n = PAGE; draw(); }, 120); } } });
    q.value = filter.q;
    var names = Object.keys(ex).sort(function (a, b) { return ex[b] - ex[a] || a.localeCompare(b, "ko"); });
    put([head(), el("div", { "class": "mc-filter" }, q,
      sel("ex", T("첨가제", "Excipient"), [["", T("첨가제 전체", "All excipients")]].concat(state.blank ? [["-", T("첨가제 표기 없음", "No excipients listed")]] : [], names.map(function (n) { return [n, n + " (" + N(ex[n]) + ")"]; }))),
      sel("st", T("상태", "Status"), [["active", T("정상 ", "Active ") + N(count.active)], ["expired", T("유효기간 만료 ", "Expired ") + N(count.expired)], ["withdrawn", T("취하·취소 ", "Withdrawn ") + N(count.withdrawn)]]
        .concat(count.unknown ? [["unknown", T("상태 확인 필요 ", "Status to confirm ") + N(count.unknown)]] : [], [["", T("모든 상태 ", "All statuses ") + N(all.length)]])),
      sel("sort", T("정렬", "Sort"), [["signal", T("시그널 먼저", "Signals first")], ["name", T("이름순", "By name")]])), res, heads, body, foot]);
    draw();
  }

  // ── 제품 한 건 ────────────────────────────────────────────
  function product(seq, mine, moved) {
    D.product(seq).then(function (p) {
      if (mine !== turn) return;
      if (!p) { put([crumb("products", TABS[1][1]), h1(T("제품을 찾지 못했습니다", "Product not found"))]); return; }
      shown = { seq: seq, p: p }; productView(p); settle(moved, view);
    }).catch(function () { if (mine === turn) failed(function () { show(); }); });
  }
  function productView(p) {
      var seq = p.seq, hits = sigs(p);
      function mark(field, name) { return hits.filter(function (x) { return x.hit.field === field && (x.hit.names || []).indexOf(name) >= 0; }); }
      function sigline(x) {
        var g = x.sig;
        return el("div", { "class": "mc-on" }, el("div", null, link("mc-p", "signal", g.id, tx(g, "title")), el("span", { "class": "mc-sub" }, tx(g, "src") + (g.published ? ", " + g.published : "")), reason(x.hit)),
          g.plan.next_due && !D.ended(p) ? el("div", null, el("time", { datetime: g.plan.next_due }, g.plan.next_due), el("span", { "class": "mc-sub" }, T("기한, ", "Deadline, ") + dday(g.plan.next_due))) : null);
      }
      var mats = p.materials.length ? p.materials : p.actives;
      var docs = [["ee", T("효능·효과", "Indications")], ["ud", T("용법·용량", "Dosage")], ["nb", T("사용상의 주의사항", "Precautions")], ["ii", T("첨부문서", "Package insert")]].filter(function (d) { return p.docs[d[0]]; });
      function hist(list) { return el("ul", { "class": "mc-hist" }, list.map(function (x) { return el("li", null, el("time", { datetime: x.date }, x.date), ko("span", "", x.what)); })); }
      var ex = p.excipients.map(function (i) { return { i: i, m: mark("excipient", i.name) }; });
      ex.sort(function (a, b) { return (b.m.length ? 1 : 0) - (a.m.length ? 1 : 0); });
      put([crumb("products", TABS[1][1]), el("header", { "class": "mc-top" }, el("div", null, ko("h1", "", pname(p)),
        el("p", { "class": "mc-meta" }, EN && p.name_en ? ko("span", "", p.name) : null, kinds(p).map(function (k) { return ko("span", "", k); }), el("span", null, pstatus(p) + (p.ended ? " " + p.ended : "")))),
        p.url ? el("a", { "class": "mc-btn", href: p.url, target: "_blank", rel: "noopener noreferrer" }, T("식약처 원문 보기", "View on MFDS")) : null),
        el("div", { "class": "mc-split" }, el("div", null,
          hits.length ? el("section", null, el("h2", null, T("시그널 " + N(hits.length) + "개", cnt(hits.length, "signal"))), hits.map(sigline)) : null,
          el("section", null, el("h2", null, T("주성분", "Active ingredients")), EN && p.actives.length > 1 && p.actives_en.length ? el("p", { "class": "mc-sub mc-ai" }, p.actives_en.join(", ")) : null, el("div", { "class": "mc-tbw" }, el("table", { "class": "mc-tb" }, el("thead", null, el("tr", null, [T("성분", "Ingredient"), T("분량", "Amount"), T("규격", "Standard")].map(function (t) { return el("th", { scope: "col" }, t); }))),
            el("tbody", null, mats.map(function (m) { return el("tr", null, el("th", { scope: "row", lang: EN && /[가-힣]/.test(ingr(p, m.name)) ? "ko" : null }, ingr(p, m.name)), ko("td", "", [m.per && m.per + " 중", m.amount].filter(Boolean).join(" ") || "–"), ko("td", "", m.spec || "–")); }))))),
          el("section", null, el("h2", null, p.excipients_known ? T("첨가제 " + N(ex.length) + "개", cnt(ex.length, "excipient")) : T("첨가제", "Excipients")),
            p.excipients_known ? el("ul", { "class": "mc-ex" }, ex.map(function (x) { return el("li", null, el("div", null, ko("b", "", x.i.name), x.i.codes.length ? el("small", null, x.i.codes.join(", ")) : null), x.m.length ? el("span", { "class": "mc-sub" }, T("시그널 " + x.m.length, cnt(x.m.length, "signal"))) : null); }))
              : el("p", null, T("허가 자료에 첨가제 표기 없음", "No excipients listed on the licence"))),
          p.history.length ? el("section", null, el("h2", null, T("변경 이력", "Change history")), hist(p.history.slice(0, 5)),
            p.history.length > 5 ? el("details", { "class": "mc-fold" }, el("summary", null, T("이전 " + N(p.history.length - 5) + "건", N(p.history.length - 5) + " earlier")), hist(p.history.slice(5))) : null) : null),
          el("aside", null, el("h2", null, T("허가사항", "Licence")), facts([[T("업체", "Company"), p.entp], [T("품목기준코드", "Item code"), p.seq], [T("허가일", "Licensed"), p.permit_date], [T("변경일", "Last changed"), p.change_date],
            [T("성상", "Appearance"), p.chart], [T("저장방법", "Storage"), p.storage], [T("유효기간", "Shelf life"), p.valid_term], [T("포장단위", "Pack"), p.pack], [T("위탁제조업체", "Contract manufacturer"), p.contract]]),
            docs.length ? [el("h2", null, T("식약처 원문", "MFDS documents")), el("ul", { "class": "mc-docs" }, docs.map(function (d) {
              return el("li", null, el("span", null, d[1]), el("a", { "class": "mc-lnk", href: p.docs[d[0]], target: "_blank", rel: "noopener noreferrer", "aria-label": d[1] + " PDF" }, T("PDF 보기", "PDF")));
            }))] : null))]);
  }

  // ── 시작 ──────────────────────────────────────────────────
  function loadRegistration() {
    var who = user; reg = "wait"; show();
    D.registration().then(function (r) { if (who !== user) return; company = r && r.company; reg = "ok"; show(); }, function () { if (who !== user) return; reg = "error"; show(); });
  }
  adopt();
  window.addEventListener("popstate", function () { fresh(); show(true); });
  D.onSession(function (u) {
    if (u && user && u.id === user.id) return;
    // 로그아웃하거나 계정이 바뀌면 앞사람의 화면과 기억을 먼저 비운다.
    user = u; company = null; state = null; reg = "wait"; D.clear(); fresh(); shown = null;
    filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE };
    view.textContent = ""; live.textContent = "";
    mail = {}; jumped = false; drawMail();
    if (u) { loadMail(); loadRegistration(); } else show();
  });
  if (user === undefined) show();
})();
