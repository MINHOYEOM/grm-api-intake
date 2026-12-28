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
  var PAGE = 20, SOON = 90, NEAR = 30, NEW_DAYS = 30;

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
  var VERDICT = { yes: T("해당", "Applies"), ask: T("확인 필요", "To confirm"), no: T("해당 아님", "Does not apply"), ref: T("관련 제품", "Related product") };
  function verdict(s, h) { return el("span", { "class": "mc-v mc-v-" + s }, (s === "ask" && h && tx(h, "need")) || VERDICT[s]); }
  // 허가 자료의 영문 주성분은 이름만 나열돼 있다. 성분이 하나일 때만 짝이 확실하다.
  function ingr(p, name) { return EN && p && p.actives.length === 1 && p.actives_en.length === 1 && p.actives[0].name === name ? p.actives_en[0] : name; }
  function basis(h) {
    var lab = { active: T("허가 주성분: ", "Active ingredient on licence: "), excipient: T("허가 첨가제: ", "Excipient on licence: "),
      product: T("품목기준코드 일치: ", "Item code match: "), name: T("제품명과 업체명 일치: ", "Product and firm name match: ") }[h.field] || "";
    return ko("span", "mc-sub", lab + (h.field === "product" ? h.seq : h.field === "active" ? ingr(h.product, h.text) : h.text));
  }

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
  var ANY = "a,button,select,input,textarea,summary";
  function put(nodes) {
    // 답을 고른 뒤 다시 그려도 키보드 위치와 보던 자리를 잃지 않게 한다.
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
  var LOST = { late: T("기한이 지난 제출", "Past-due submission"), due7: T("기한 7일 전", "7 days before deadline"), due30: T("기한 30일 전", "30 days before deadline"),
    due90: T("기한 90일 전", "90 days before deadline"), check: T("확인 필요", "To confirm"), "new": T("새 시그널", "New signal") };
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
            [T("업체허가번호", "Company licence no."), c.entps.map(function (e) { return e.no; }).join(", ")]]),
          sigs.length ? [el("h3", null, T("바로 확인할 시그널", "Signals to check")), el("ul", { "class": "mc-mini" }, sigs.map(function (g) {
            return el("li", null, el("b", null, tx(g, "title")), el("span", null, cnt(g.hits.length, "product")));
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
        if (!off.dataset.sure) { off.dataset.sure = "1"; off.textContent = T(cname(company) + " 등록과 입력한 내용을 모두 지우기", "Delete " + cname(company) + " and everything entered"); return; }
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
  function closed(g) { return g.note.status === "done" || g.note.status === "not_applicable"; }
  function past(d) { return daysTo(d) < 0; }
  function newest(a, b) { return (a.published || "") < (b.published || "") ? 1 : -1; }
  function groups(s) {
    var g = { term: [], own: [], regs: [], cases: [], rest: [], closed: [] }, held = {};
    Object.keys(pins).forEach(function (k) { held[pins[k].id] = true; });
    s.signals.forEach(function (x) {
      var open = x.count.yes + x.count.ask + x.count.ref + (x.own ? x.ended.length : 0);   // 회수·처분은 만료·취하 제품에도 남는다
      if (closed(x)) g.closed.push(x);
      else if (held[x.id]) (x.stages ? g.term : g.regs).push(x);   // 방금 답한 줄은 이 화면을 떠날 때까지 제자리에 둔다
      else if (!open) g.rest.push(x);
      else (x.stages ? g.term : x.own ? g.own : x.ref ? g.cases : g.regs).push(x);
    });
    g.regs.sort(function (a, b) { return (a.due || "9") < (b.due || "9") ? -1 : 1; });
    [g.own, g.cases, g.rest, g.closed].forEach(function (l) { l.sort(newest); });
    g.open = g.term.concat(g.own, g.regs, g.cases);
    return g;
  }
  // 재평가 공고를 '제출 하나'씩 풀어 놓는다 — 놓친 것(late), 날짜를 정할 것(pick), 다음 기한(next), 통보 대기(wait), 낸 것(sent).
  function agenda(list) {
    var by = {}, all = [];
    function box(m) { var e = by[m.id]; if (!e) { e = by[m.id] = { id: m.id, kind: m.kind, g: m.g, x: m.x, due: m.due, rows: [] }; all.push(e); } return e; }
    function meta(kind, g, x, due) { return { id: [kind, g.id, x ? x.key : "", due || ""].join("|"), kind: kind, g: g, x: x, due: due }; }
    list.forEach(function (g) {
      g.hits.forEach(function (h) {
        var d = h.deadline;
        if (!d || h.reported) return;
        if (d.state === "confirm_target" || d.state === "choose_track") { box(d.due && !past(d.due) ? meta("next", g, null, d.due) : meta("pick", g)).rows.push({ h: h }); return; }
        var went = false;
        h.steps.forEach(function (s) {
          var x = s.stage;
          if (s.sent) box(meta("sent", g, x, x.due)).rows.push({ h: h, s: s });
          else if (x.due && past(x.due)) box(meta("late", g, x, x.due)).rows.push({ h: h, s: s });
          else if (!went && (d.state === "open" ? x.due === d.due : !x.due)) { went = true; box(meta(x.due ? "next" : "wait", g, x, x.due)).rows.push({ h: h, s: s }); }
        });
      });
    });
    Object.keys(pins).forEach(function (k) {
      var p = pins[k], g = p.at && list.filter(function (x) { return x.id === p.id; })[0], h = g && g.hits.filter(function (x) { return x.seq === p.seq; })[0];
      if (!h) return;
      p.at.g = g;
      var e = box(p.at), row = e.rows.filter(function (x) { return x.h.seq === p.seq; })[0];
      if (p.q) { if (!row) e.rows.push(row = { h: h, held: true }); (row.q = row.q || []).push(p.q); }
    });
    // 같은 제출을 이미 낸 제품은 그 묶음의 아래쪽에 함께 둔다.
    all.slice().forEach(function (e) {
      if (e.kind !== "late" && e.kind !== "next" && e.kind !== "wait") return;
      var o = e.x && by[["sent", e.g.id, e.x.key, e.x.due || ""].join("|")];
      if (!o || o.used) return;
      o.used = true; e.rows = e.rows.concat(o.rows);
    });
    // 통보받은 날을 적으면 그 제품은 다음 기한으로 옮겨 간다 — 적은 칸도 떠날 때까지 남긴다.
    Object.keys(pins).forEach(function (k) {
      var p = pins[k], e = p.at && !p.q && by[p.at.id], h = e && e.g.hits.filter(function (x) { return x.seq === p.seq; })[0];
      if (!h || !h.steps || e.rows.some(function (x) { return x.h.seq === p.seq; })) return;
      var st = h.steps.filter(function (x) { return e.x && x.stage.key === e.x.key; })[0];
      if (st) e.rows.push({ h: h, s: st, extra: true });
    });
    // 처음 순서를 지킨다. 이미 낸 제품만 뒤로 보내되, 방금 답한 줄은 자리를 옮기지 않는다.
    all.forEach(function (e) {
      var stay = {}; Object.keys(pins).forEach(function (k) { if (pins[k].at && pins[k].at.id === e.id) stay[pins[k].seq] = 1; });
      var at = function (r) { return e.g.hits.indexOf(r.h) + (r.s && r.s.sent && !stay[r.h.seq] ? 1e6 : 0); };
      e.rows.sort(function (a, b) { return at(a) - at(b); });
    });
    var of = function (kind) { return all.filter(function (e) { return e.kind === kind && !e.used && e.rows.length; }).sort(function (a, b) { return (a.due || "") < (b.due || "") ? -1 : (a.due || "") > (b.due || "") ? 1 : 0; }); };
    var todo = function (l) { return l.reduce(function (n, e) { return n + left(e, true).length; }, 0); };
    var r = { late: of("late"), pick: of("pick"), next: of("next"), wait: of("wait"), sent: of("sent") };
    r.n = { late: todo(r.late), pick: todo(r.pick), wait: todo(r.wait), next: r.next.filter(function (e) { return left(e, true).length && daysTo(e.due) <= SOON; }).length };
    return r;
  }
  // 아직 남은 제품. 위쪽 숫자(기한 지난 제출, 90일 안 기한)에서는 제외 신청한 제품을 뺀다. 목록의 날짜는 그대로 남는다.
  function left(e, strict) { return e.rows.filter(function (r) { return !r.held && !r.extra && !(r.s && r.s.sent) && !(strict && (e.kind === "late" || e.kind === "next") && r.h.excluded); }); }
  function tally(g) {
    var c = g.count, t = trackOf(g);
    return ["yes", "ask", "ref", "no"].filter(function (k) { return c[k]; }).map(function (k) { return VERDICT[k] + " " + N(c[k]); })
      .concat(g.choose && t ? tx(t, "need") + " " + N(g.choose) : [], g.late ? T("기한 지남 ", "Past due ") + N(g.late) : []).join(" · ");
  }
  function whom(g) {
    if (g.ref && g.count.ref) return el("div", { "class": "mc-who" }, el("b", null, T("관련 제품 " + N(g.count.ref) + "개", cnt(g.count.ref, "related product"))), basis(g.hits[0]));
    var h = g.hits[0] || g.ended[0], more = (g.hits.length || g.ended.length) - 1;
    return el("div", { "class": "mc-who" }, el("b", null, pname(h.product), more ? T(" 외 " + N(more) + "개", " and " + N(more) + " more") : ""), basis(h),
      g.hits.length ? el("span", { "class": "mc-sub" }, tally(g)) : el("span", { "class": "mc-sub" }, T("만료·취하 제품", "Expired or withdrawn product")));
  }
  function src(g) { return tx(g, "kind") + " · " + tx(g, "src"); }
  // 빠진 자료는 숫자와 같은 자리에서 밝힌다 — '없음'으로 읽히지 않게.
  function gaps(g) {
    var out = [], blank = g ? g.blank.length : state.blank;
    if (state.products.length < state.total) out.push(T("전체 " + N(state.total) + "개 중 " + N(state.products.length) + "개만 불러옴", "Only " + N(state.products.length) + " of " + N(state.total) + " products loaded"));
    state.sources.forEach(function (s) {
      if (!s.stale) return;
      out.push(tx(s, "name") + T(" 새 자료 확인하지 못함", ": not checked") + (s.ok_at ? T(", 마지막 확인 ", ", last checked ") + stamp(s.ok_at) : ""));
    });
    if (!state.sources.length) out.push(T("시그널 확인하지 못함", "Signals not checked"));
    if (blank) out.push([T("첨가제 자료가 없는 제품 " + N(blank) + "개, 첨가제 시그널 확인 필요 ", cnt(blank, "product") + " with no excipient data: excipient signals to confirm "),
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
  function none(t, sub) { return el("div", { "class": "mc-nn" }, el("b", null, t), sub ? el("span", { "class": "mc-sub" }, sub) : null); }
  function more(k, n, label) { return button("mc-lnk", label || T("제품 " + N(n) + "개 더 보기", cnt(n, "more product")), function () { open[k] = true; redraw(); }, "more|" + k); }
  function home() {
    var g = groups(state), a = agenda(g.term), n = a.n;
    var asks = g.regs.filter(function (x) { return x.count.ask; }).length, news = g.cases.filter(function (x) { return x.published && daysTo(x.published) >= -NEW_DAYS; });
    var soon = n.next + g.regs.filter(function (x) { return x.due && !past(x.due) && daysTo(x.due) <= SOON; }).length;
    var needs = a.pick.map(pickName), same = needs.length && needs.every(function (x) { return x === needs[0]; });
    var tiles = [n.late && [n.late, T("기한 지난 제출", "Past due"), true], g.own.length && [g.own.length, T("회수·처분", "Recalls and actions"), true],
      n.pick && [n.pick, same ? T(needs[0] + " 확인", needs[0] + " to confirm") : T("기한을 정할 제품", "Deadline to confirm"), true],
      [soon, T(SOON + "일 안 기한", "Due in " + SOON + " days")], n.wait && [n.wait, T("기한 통보 대기", "Awaiting a date")],
      [asks, T("확인할 규제", "Rules to confirm")], [news.length, T("새 사례", "New cases")]].filter(Boolean);
    var nums = el("dl", { "class": "mc-nums" }, tiles.map(function (x, i) {
      return el("div", { "class": x[2] && !i ? "mc-hot" : null }, el("dt", null, x[1]), el("dd", null, N(x[0])));
    }));
    var out = [head(state.products.length ? nums : null)];
    if (!state.products.length) { put(out.concat(el("p", { "class": "mc-empty" }, T("식약처 허가 제품 없음", "No products licensed by MFDS")), bell)); return; }
    var unsure = state.sources.length ? "" : T("시그널 확인하지 못함", "Signals not checked");
    if (a.late.length) out.push(el("h2", null, T("기한이 지난 제출", "Past-due submissions")), el("div", { "class": "mc-dus" }, a.late.map(due)));
    drawMail(); out.push(lost);
    if (g.own.length) out.push(el("h2", null, T("회사와 등록 제품의 회수·처분", "Recalls and actions on your company and products")), el("div", { "class": "mc-dus" }, g.own.slice(0, open.own ? 99 : 3).map(action)),
      g.own.length > 3 && !open.own ? more("own", 0, T(N(g.own.length - 3) + "건 더 보기", N(g.own.length - 3) + " more")) : null);
    out.push(el("h2", null, T("다가오는 기한", "Upcoming deadlines")), upcoming(a) || none(unsure || T("확인한 공고에서 걸리는 기한 없음", "No deadlines in the notices checked")));
    if (a.sent.length) out.push(el("h2", null, T("제출을 마친 기한", "Submitted")), el("ul", { "class": "mc-lines" }, a.sent.map(function (e) { return dueLine(e, T("제출함", "Submitted")); })));
    out.push(el("h2", null, T("제품에 걸리는 규제", "Rules affecting your products")),
      g.regs.length ? [g.regs.slice(0, 3).map(lead), g.regs.length > 3 ? rows(g.regs.slice(3)) : null] : none(unsure || T("확인한 자료에서 걸리는 규제 없음", "No rules matched in the sources checked")));
    if (g.cases.length) out.push(el("h2", null, T("다른 회사 사례", "Cases at other companies")), cases(g.cases, news));
    if (g.closed.length) out.push(el("h2", null, T("처리한 시그널", "Closed signals")), rows(g.closed));
    if (g.rest.length) out.push(el("h2", null, T("지난 시그널", "Earlier signals")), rows(g.rest));
    out.push(coverage(), bell);
    put(out);
  }
  function cases(list, news) {
    var top = news.slice(0, 2), rest = list.filter(function (x) { return top.indexOf(x) < 0; }), few = open.cases ? rest : rest.slice(0, 5);
    return [top.length ? el("div", { "class": "mc-two" }, top.map(function (x) {
      return el("article", { "class": "mc-card mc-new" }, el("p", { "class": "mc-src" }, el("time", { datetime: x.published }, x.published), tx(x, "src")),
        el("h3", null, link("", "signal", x.id, tx(x, "title"))), el("p", null, tx(x, "summary")), whom(x));
    })) : null, few.length ? el("div", { "class": top.length ? "mc-under" : null }, rows(few)) : null,
      rest.length > few.length ? more("cases", 0, T("사례 " + N(rest.length - few.length) + "건 더 보기", N(rest.length - few.length) + " more cases")) : null];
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

  // ── 기한 ──────────────────────────────────────────────────
  function original(g) {
    return /^https:\/\//.test(g.url || "") ? el("a", { "class": "mc-lnk", href: g.url, target: "_blank", rel: "noopener noreferrer", "aria-label": tx(g, "src") + ", " + T("공고 원문", "notice in Korean") }, T("공고 원문", "Notice (Korean)")) : null;
  }
  function dueTitle(e) { return e.x ? T(e.g.kind + " " + e.x.label + " 제출", tx(e.g, "kind") + ": " + tx(e.x, "label")) : tx(e.g, "title"); }
  function upcoming(a) {
    if (!a.pick.length && !a.next.length && !a.wait.length) return null;
    var busy = {}; Object.keys(pins).forEach(function (k) { if (pins[k].at) busy[pins[k].at.id] = true; });
    var full = [], line = [], far = [];
    a.next.forEach(function (e) {
      var d = daysTo(e.due);
      if (busy[e.id] || (d <= NEAR && full.length < 3)) full.push(e); else if (d <= SOON) line.push(e); else far.push(e);
    });
    var li = function (e) { return dueLine(e, dday(e.due)); };
    return [el("div", { "class": "mc-dus" }, a.pick.concat(full, a.wait).map(due)), line.length ? el("ul", { "class": "mc-lines" }, line.map(li)) : null,
      far.length ? el("details", { "class": "mc-fold", open: open.far || (!a.pick.length && !full.length && !a.wait.length && !line.length), on: { toggle: function (e) { open.far = e.currentTarget.open; } } },
        el("summary", null, el("span", null, T(SOON + "일 뒤 기한 " + N(far.length) + "건", cnt(far.length, "deadline") + " after " + SOON + " days"), " ", el("span", { "class": "mc-sub" }, T(far[0].due + "부터", "from " + far[0].due)))), el("ul", { "class": "mc-lines" }, far.map(li))) : null];
  }
  function dueLine(e, state2) {
    return el("li", null, el("div", { "class": "mc-d" }, e.due || ""), el("div", null, link("mc-p", "signal", e.g.id, dueTitle(e), "line|" + e.id), el("span", { "class": "mc-sub" }, tx(e.g, "src"))),
      el("span", { "class": "mc-sub" }, state2), el("span", null, T("제품 " + N(e.rows.length) + "개", cnt(e.rows.length, "product"))));
  }
  function due(e) {
    var n = left(e).length || e.rows.length, few = open[e.id] ? e.rows : e.rows.slice(0, 3);
    var held = e.rows.filter(function (r) { return few.indexOf(r) < 0 && (r.held || r.q || (r.s && flash[key(e.g, r.h, r.s.stage.key)])); });
    few = few.concat(held);
    var count = T("제품 " + N(n) + "개", cnt(n, "product"));
    var side = e.kind === "pick" ? [el("b", { "class": "mc-w" }, T(pickName(e) + " 확인", e.rows.some(function (r) { return r.h.status !== "yes"; }) ? "Confirm if in scope" : "Confirm the " + pickName(e).toLowerCase())), el("span", null, count)]
      : e.kind === "wait" ? [el("b", { "class": "mc-w" }, T("기한 통보 대기", "Awaiting a date")), el("span", null, count)]
      : [el("b", null, el("time", { datetime: e.due }, e.due)), el("span", null, e.kind === "late" ? T("기한 지남", "Past due") : dday(e.due))];
    return el("article", { "class": "mc-du" }, el("div", { "class": "mc-du-d" }, side),
      el("div", { "class": "mc-du-b" }, el("h3", null, link("", "signal", e.g.id, dueTitle(e), "due|" + e.id)), el("span", { "class": "mc-sub" }, tx(e.g, "src")),
        e.kind === "wait" ? el("span", { "class": "mc-sub" }, tx(e.x, "due_text")) : null, e.kind === "pick" ? trackTable(e.g, sure(e.rows.map(function (r) { return r.h; }))) : null,
        el("ul", { "class": "mc-prs" }, few.map(function (r) { return dueRow(e, r); })),
        e.rows.length > few.length ? more(e.id, e.rows.length - few.length) : null,
        e.kind === "next" && e.x ? later(e) : null),
      original(e.g));
  }
  // 날짜를 정할 묶음이 묻는 것 — 대상 여부가 먼저고, 그다음이 갈래다.
  function pickName(e) {
    var q = trackOf(e.g);
    return !q || e.rows.some(function (r) { return r.h.status !== "yes"; }) ? T("대상 여부", "In scope") : tx(q, "label");
  }
  function trackTable(g, ok) {
    var q = trackOf(g), at = function (x) { return q ? q.options.map(function (o) { return o.track; }).indexOf(x.track) : 0; };
    return el("ul", { "class": "mc-trk" }, g.stages.slice().sort(function (a, b) { return at(a) - at(b); }).map(function (x) {
      var o = q && q.options.filter(function (y) { return y.track === x.track; })[0];
      return el("li", null, el("span", null, o ? T(o.ko, o.en) : ""), el("span", null, tx(x, "label")), x.due ? el("span", null, el("time", { datetime: x.due }, x.due), ok && past(x.due) ? el("small", null, T("기한 지남", "Past due")) : null) : el("small", null, tx(x, "due_text")));
    }));
  }
  // 날짜가 아직 없는 다음 단계는 앞 단계 아래에 한 줄로 알린다.
  function later(e) {
    return e.g.stages.filter(function (x) { return !x.due && x.track === e.x.track; }).map(function (x) {
      return el("p", { "class": "mc-later" }, el("b", null, tx(x, "label")), el("span", null, tx(x, "due_text")));
    });
  }
  function dot(yes, text) { return el("span", { "class": "mc-dot" + (yes ? " mc-dot-y" : "") }, text); }
  function dueRow(e, r) {
    var g = e.g, h = r.h, s = r.s, at = { id: e.id, kind: e.kind, x: e.x, due: e.due }, pin = { id: g.id, seq: h.seq, at: at }, ctl = [], info = [];
    var qs = (r.q || []).slice(), k;
    var ask = function (id) { var a = (g.asks || []).filter(function (x) { return x.id === id; })[0]; return a && answerField(g, h, a, { id: g.id, seq: h.seq, at: at, q: id }); };
    if (r.held && h.field === "product") info.push(dot(true, T("공고 대상 품목", "Listed in the notice")));
    if (!s && !r.held) {
      var next = h.status === "ask" ? h.asks.filter(function (a) { return !a.value; })[0] : h.track;
      if (next && qs.indexOf(next.id) < 0) qs.push(next.id);
      info.push(h.field === "product" ? dot(true, T("공고 대상 품목", "Listed in the notice")) : h.status === "ask" ? dot(false, tx(h, "need") || VERDICT.ask) : dot(true, VERDICT.yes));
    }
    if (s) {
      var t = h.track, o = t && opt(t, t.value);
      k = g.id + "|" + h.seq + "|track|" + e.id;
      if (o && qs.indexOf(t.id) < 0) {
        if (open[k]) qs.push(t.id);
        else info.push(el("span", { "class": "mc-sub" }, T(o.ko, o.en), " ", button("mc-lnk mc-in", T("바꾸기", "Change"), function () { open[k] = true; keep = key(g, h, t.id); redraw(); }, k, pname(h.product) + " " + tx(e.x, "label") + ", " + T(t.label + " 바꾸기", "change " + tx(t, "label").toLowerCase()))));
      }
      if (e.kind === "wait") h.steps.forEach(function (y) { if (y.sent) info.push(dot(true, T(y.stage.label + " 제출함", "Submitted: " + tx(y.stage, "label")))); });
      if (s.sent) info.push(dot(true, T("제출함", "Submitted")));
      else if (h.excluded) info.push(dot(false, T("제외 신청함, 결과 확인 필요", "Exemption requested, result to confirm")));
      else if (e.kind === "late") info.push(s.value === "preparing" ? dot(false, T("준비 중", "Preparing")) : dot(false, T("제출 상태 입력 안 됨", "Submission status not entered")));
      ctl.push(e.kind === "wait" && !s.sent ? dateField(g, h, s, pin) : statusField(g, h, s, pin, e.kind === "late"));
    }
    return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), info), el("div", { "class": "mc-ans" }, qs.map(ask), ctl));
  }
  function action(g) {
    var all = g.hits.concat(g.ended).filter(function (h) { return !h.reported; }), few = open["own|" + g.id] ? all : all.slice(0, 3);
    return el("article", { "class": "mc-du" }, el("div", { "class": "mc-du-d" }, el("b", null, g.published ? el("time", { datetime: g.published }, g.published) : "–"), el("span", null, tx(g, "kind"))),
      el("div", { "class": "mc-du-b" }, el("h3", null, link("", "signal", g.id, tx(g, "title"), "due|" + g.id)), tx(g, "summary") ? el("span", { "class": "mc-sub" }, tx(g, "summary")) : null, el("span", { "class": "mc-sub" }, tx(g, "src")),
        el("ul", { "class": "mc-prs" }, few.map(function (h) { return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), el("span", { "class": "mc-sub" }, T("제품 상태: ", "Status: ") + pstatus(h.product)))); })),
        all.length > few.length ? more("own|" + g.id, all.length - few.length) : null), original(g));
  }
  function trackOf(g) { return (g.asks || []).filter(function (a) { return a.options.some(function (o) { return o.track; }); })[0]; }
  function missed(g) {
    var n = g.stages ? agenda([g]).n.late : 0;
    return n ? el("p", { "class": "mc-miss" }, T("기한 지난 제출 " + N(n), cnt(n, "past-due submission"))) : null;
  }
  // 대상인지 모르거나 갈래마다 첫 기한이 같으면 날짜만 적고 '기한 지남'으로 단정하지 않는다.
  function sure(hits) { return !hits.some(function (h) { return h.status !== "yes" || (h.deadline && h.deadline.state === "choose_track" && h.deadline.due); }); }
  function gone(d) { return past(d) ? T("기한 지남", "Past due") : dday(d); }
  function when(g) {
    if (g.due) return el("div", { "class": "mc-date" + (daysTo(g.due) < 0 ? " mc-late" : "") }, el("b", null, g.due),
      (g.stages ? T("제품 " + N(g.due_items) + "개", cnt(g.due_items, "product")) : tx(g, "due_label")) + ", " + dday(g.due));
    var q = g.choose && trackOf(g);
    return q ? el("div", { "class": "mc-date mc-pick" }, el("b", null, tx(q, "need")), T("제품 " + N(g.choose) + "개", cnt(g.choose, "product"))) : null;
  }
  function stageRow(x, ok) {
    return el("li", { "class": x.due && daysTo(x.due) < 0 ? "mc-st-past" : null }, x.due ? el("time", { datetime: x.due }, x.due) : el("span", null, "–"),
      el("span", null, tx(x, "label"), x.due ? null : el("span", { "class": "mc-sub" }, tx(x, "due_text"))), el("span", null, x.due && (ok || !past(x.due)) ? gone(x.due) : ""));
  }
  // 갈래마다 묶어 모두 보인다 — 어느 품목이 어느 갈래인지 모르므로 대표 기한을 고르지 않는다.
  function stages(g) {
    if (!g.stages) return null;
    var q = trackOf(g);
    var part = q ? q.options.map(function (o) { return [T(o.ko, o.en), g.stages.filter(function (x) { return x.track === o.track; })]; }) : [["", g.stages]];
    return el("div", { "class": "mc-tracks" }, part.map(function (p) {
      return p[1].length ? el("div", null, p[0] ? el("p", { "class": "mc-sub" }, p[0]) : null, el("ol", { "class": "mc-stages" }, p[1].map(function (x) { return stageRow(x, sure(g.hits)); }))) : null;
    }));
  }
  function lead(g) {
    var all = g.hits.length ? g.hits : g.ended, few = all.length > 8 ? all.slice(0, 6) : all;
    all.forEach(function (h) { if (few.indexOf(h) < 0 && Object.keys(pins).some(function (k) { return pins[k].id === g.id && pins[k].seq === h.seq; })) few.push(h); });
    return el("article", { "class": "mc-lead" }, el("div", { "class": "mc-lead-h" }, el("div", null, el("p", { "class": "mc-src" }, g.due || !g.published ? null : el("time", { datetime: g.published }, g.published), src(g)), el("h3", null, tx(g, "title")), el("p", null, tx(g, "summary"))),
      when(g), link("mc-btn", "signal", g.id, T("근거와 제품 보기", "View basis and products"), "open|" + g.id)),
      el("div", { "class": "mc-lead-b" }, el("p", { "class": "mc-hd" }, el("b", null, T("제품 " + N(all.length) + "개", cnt(all.length, "product"))), el("span", { "class": "mc-sub" }, tally(g))),
        el("ul", { "class": "mc-grid" }, few.map(function (h) { return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), basis(h), judged(h)), answer(g, h)); })),
        all.length > few.length ? link("mc-btn mc-all", "signal", g.id, T("제품 " + N(all.length) + "개 모두 보기", "View all " + N(all.length) + " products"), "all|" + g.id) : null));
  }
  function rows(list) {
    return el("ul", { "class": "mc-rows" }, list.map(function (g) {
      return el("li", null, el("div", { "class": "mc-d" }, g.published || g.due),
        el("div", null, link("mc-p", "signal", g.id, tx(g, "title")), el("span", { "class": "mc-sub" }, tx(g, "src")), g.note.status && g.note.status !== "open" ? el("span", { "class": "mc-sub" }, NOTE[g.note.status]) : null), whom(g));
    }));
  }

  // ── 답 고르기 — 한 번에 한 질문만 보인다 ───────────────────
  function opt(q, v) { return q.options.filter(function (o) { return o.v === v; })[0]; }
  // 저장 — 마우스와 손가락은 고르는 대로, 키보드는 Enter 나 칸을 벗어날 때(지나가는 값이 저장되지 않게).
  //   flash = 칸마다 지금 상태(pend·ing·ok·back·no). 숫자와 판정은 저장이 끝난 자료(state)로만 다시 그린다.
  //   pins = 이 화면에서 방금 답한 줄. 떠날 때까지 제자리에 두어 되돌릴 수 있게 한다.
  var flash = {}, pins = {}, open = {}, draft = null, shown = null;
  function fresh() { flash = {}; pins = {}; open = {}; draft = null; miss.textContent = ""; }
  function key(g, h, q) { return g.id + "|" + h.seq + "|" + q; }
  function save(o, v, undo) {
    var was = o.value, mine = flash, who = user;
    if (v === was) { delete mine[o.k]; redraw(); return; }
    mine[o.k] = { kind: "ing", v: v }; live.textContent = T("저장 중", "Saving");
    if (o.pin && here().v === "signals") pins[o.k] = o.pin;
    redraw();
    o.run(v).then(function () {
      if (who !== user) return;
      mine[o.k] = { kind: undo ? "back" : "ok", old: was, at: new Date().toTimeString().slice(0, 5) };
      live.textContent = undo ? T("되돌렸습니다", "Restored") : T("저장했습니다", "Saved"); redraw();
    }, function () {
      if (who !== user) return;
      mine[o.k] = { kind: "no", v: v };
      live.textContent = T("저장하지 못했습니다", "Not saved");
      if (mine !== flash) miss.textContent = live.textContent = T("저장하지 못함: ", "Not saved: ") + o.label;
      redraw();
    });
  }
  function said(o, v) { var x = o.q && opt(o.q, v); return x ? T(x.ko, x.en) : v || T("입력 안 됨", "not entered"); }
  function slot(o) {
    var f = flash[o.k] || {}, t = { pend: T("저장 전", "Not saved yet"), ing: T("저장 중", "Saving"), ok: T("저장됨 ", "Saved ") + f.at, back: T("되돌림 ", "Restored ") + f.at,
      no: o.bulk ? T("저장하지 못함", "Not saved") : T("저장하지 못함, 저장된 상태: ", "Not saved. Last saved: ") + said(o, o.value) }[f.kind];
    return el("span", { "class": "mc-svs" + (f.kind ? " mc-s-" + f.kind : "") }, t ? el("span", null, t) : null,
      f.kind === "ok" && !o.bulk ? button("mc-lnk", T("되돌리기", "Undo"), function () { keep = o.k; save(o, f.old, true); }, o.k + "|undo") : null,
      f.kind === "no" ? button("mc-lnk", T("다시 저장", "Save again"), function () { keep = o.k; save(o, f.v); }, o.k + "|again") : null);
  }
  function field(o) {
    var f = flash[o.k] || {}, now = "v" in f ? f.v : o.value, keyed = false, note = slot(o), n;
    var on = { pointerdown: function () { keyed = false; },
      keydown: function (e) { keyed = true; if (e.key === "Enter" && flash[o.k] && flash[o.k].kind === "pend") { e.preventDefault(); save(o, n.value); } },
      change: function () {
        if (f.kind === "ing") { n.value = f.v; return; }
        if (!n.validity.valid) return;
        if (!keyed) { save(o, n.value); return; }
        if (n.value === o.value) delete flash[o.k]; else flash[o.k] = { kind: "pend", v: n.value };
        var s = slot(o); note.replaceWith(s); note = s;
      },
      blur: function () { setTimeout(function () { var p = flash[o.k]; if (p && p.kind === "pend") save(o, p.v); }, 0); } };
    n = o.q ? el("select", { "aria-label": o.label, "data-k": o.k, "aria-busy": f.kind === "ing" ? "true" : null, on: on }, el("option", { value: "" }, o.empty || tx(o.q, "label") + T(" 선택", "?")), o.q.options.map(function (x) {
      return el("option", { value: x.v, selected: x.v === now }, T(x.ko, x.en));
    })) : el("input", { type: "date", min: "2020-01-01", max: "2099-12-31", value: now, "aria-label": o.label, "data-k": o.k, "aria-busy": f.kind === "ing" ? "true" : null, on: on });
    return el("span", { "class": "mc-f" }, n, note);
  }
  function answerField(g, h, q, pin) {
    var v = (state.answers[g.id + "|" + h.seq] || {})[q.id] || "";
    return field({ k: key(g, h, q.id), q: q, label: pname(h.product) + ", " + tx(q, "label"), value: opt(q, v) ? v : "", pin: pin, run: function (x) { return D.answer(state, g.id, [h.seq], q.id, x); } });
  }
  var SENT = { label: "제출 상태", label_en: "Submission status", options: [{ v: "preparing", ko: "준비 중", en: "Preparing" }, { v: "yes", ko: "제출함", en: "Submitted" }, { v: "excluded", ko: "제외 신청", en: "Exemption requested" }] };
  // 제출 상태 한 칸이 답 둘(submitted_<단계 key>·exclusion)을 맡는다. 제출함은 제외 신청 기록을 지우지 않는다.
  function statusField(g, h, s, pin, late) {
    var sub = "submitted_" + s.stage.key, put1 = function (q, v) { return D.answer(state, g.id, [h.seq], q, v); };
    var o = { k: key(g, h, s.stage.key), q: SENT, empty: tx(SENT, "label"), label: pname(h.product) + ", " + tx(s.stage, "label") + ", " + tx(SENT, "label"), value: s.sent ? "yes" : h.excluded ? "excluded" : s.value, pin: pin,
      run: function (v) {
        var one = v === "excluded" ? (s.sent ? put1(sub, "") : Promise.resolve()) : v !== s.value ? put1(sub, v) : Promise.resolve();
        return one.then(function () { return v === "excluded" ? (h.excluded ? null : put1("exclusion", "requested")) : v !== "yes" && h.excluded ? put1("exclusion", "") : null; });
      } };
    if (!late || s.sent || h.excluded || "v" in (flash[o.k] || {})) return field(o);
    return el("span", { "class": "mc-f" }, el("button", { type: "button", "class": "mc-btn", "data-k": o.k, "aria-label": pname(h.product) + ", " + tx(s.stage, "label") + ", " + T("제출함으로 표시", "Mark as submitted"), on: { click: function () { save(o, "yes"); } } }, T("제출함으로 표시", "Mark as submitted")),
      slot(o), el("button", { type: "button", "class": "mc-lnk", "aria-label": pname(h.product) + ", " + T("제외 신청함", "Exemption requested"), on: { click: function () { keep = o.k; save(o, "excluded"); } } }, T("제외 신청함", "Exemption requested")));
  }
  function dateField(g, h, s, pin) {
    var k = key(g, h, s.stage.key + "|due"), name = T("통보받은 기한 추가", "Add the notified date");
    if (!h.typed && !open[k] && !flash[k]) return button("mc-btn", name, function () { open[k] = true; keep = k; redraw(); }, k);
    return el("label", { "class": "mc-own" }, T("통보받은 기한", "Notified date"), field({ k: k, date: true, label: pname(h.product) + ", " + name, value: h.typed, pin: pin, run: function (v) { return D.answer(state, g.id, [h.seq], "due_result", v); } }));
  }
  function redraw() { var h = here(); if (!state) return; if (h.v === "signal") signal(h.id); else if (h.v === "product") { if (shown && shown.seq === h.id) productView(shown.p); } else if (h.v === "signals") home(); }
  function judged(h) { return h.reported ? null : el("div", { "class": "mc-j" }, verdict(h.status, h)); }
  function answer(g, h) {
    if (h.reported) return el("div", { "class": "mc-ans" }, el("span", { "class": "mc-sub" }, T("맞지 않음으로 알림", "Reported as wrong")));
    var box = el("div", { "class": "mc-ans" }), done = false;
    h.asks.forEach(function (q) {
      var o = opt(q, q.value);
      if (done || (h.status === "no" && !o)) return;   // 이미 해당 아님이면 더 묻지 않는다
      box.appendChild(answerField(g, h, q, { id: g.id, seq: h.seq }));
      if (!o || o.hit === false) done = true;
    });
    if (h.deadline) term(g, h, box);
    return box;
  }
  // 시그널·제품 화면에서 한 품목의 기한 — 갈래를 고르면 그 갈래의 단계마다 날짜와 제출 상태가 나온다.
  function term(g, h, box) {
    if (h.track) box.appendChild(answerField(g, h, h.track));
    if (!h.steps.length) return;
    box.appendChild(el("ol", { "class": "mc-terms" }, h.steps.map(function (s) {
      var x = s.stage;
      return el("li", { "class": s.sent ? "mc-st-past" : (h.deadline.missed || []).indexOf(x.key) >= 0 ? "mc-st-now" : null },
        x.due ? el("b", null, x.due + (s.sent ? "" : ", " + gone(x.due))) : null, el("span", { "class": "mc-sub" }, tx(x, "label")),
        !x.due ? el("span", { "class": "mc-sub" }, tx(x, "due_text")) : null,
        !s.sent && (!x.due || x.typed) ? dateField(g, h, s) : null, statusField(g, h, s));
    })));
    if (h.excluded && h.deadline.state !== "submitted") box.appendChild(dot(false, T("제외 신청함, 결과 확인 필요", "Exemption requested, result to confirm")));
  }

  // ── 시그널 한 건 ──────────────────────────────────────────
  var NOTE = { open: T("확인 전", "Not checked"), doing: T("진행 중", "In progress"), done: T("완료", "Done"), not_applicable: T("해당 없음", "Not applicable") };
  function crumb(v, label) { return el("p", { "class": "mc-crumb" }, link("", v, null, label)); }
  function signal(id) {
    if (!state) return;
    var g = state.signals.filter(function (x) { return x.id === id; })[0];
    if (!g) { put([crumb("signals", TABS[0][1]), h1(T("시그널을 찾지 못했습니다", "Signal not found"))]); return; }
    var next = function (h) { return h.status === "ask" ? h.asks.filter(function (a) { return !a.value; })[0] : h.track && !h.track.value ? h.track : null; };
    var open = g.hits.filter(function (h) { return !h.reported && next(h); });
    var bulk = null;
    // 지금 같은 질문이 떠 있는 제품끼리만 묶는다 — 가장 많은 묶음 하나.
    var by = {};
    open = open.filter(function (h) { return !next(h).marked; });   // 허가 표기에 다른 값이 있는 제품은 따로 답한다
    open.forEach(function (h) { var i = next(h).id; (by[i] = by[i] || []).push(h); });
    var most = Object.keys(by).map(function (i) { return by[i]; }).sort(function (a, b) { return b.length - a.length; })[0] || [];
    if (most.length > 2) {
      var q = next(most[0]), same = most.map(function (h) { return h.seq; });
      var lab = T("남은 " + N(same.length) + "개에 한 번에", "Apply to the remaining " + N(same.length));
      bulk = el("div", { "class": "mc-bulk" }, el("span", null, lab), field({ k: g.id + "|bulk", q: q, bulk: true, label: lab + ", " + tx(q, "label"), value: "", run: function (v) { return D.answer(state, g.id, same, q.id, v); } }));
    }
    function line(h) {
      return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), basis(h), !D.ended(h.product) || h.own ? judged(h) : null, h.product.status === "active" ? null : el("span", { "class": "mc-sub" }, pstatus(h.product) + (h.product.ended ? " " + h.product.ended : ""))),
        !D.ended(h.product) || h.own ? answer(g, h) : el("div"),
        button("mc-lnk mc-wrong", h.reported ? T("되돌리기", "Undo") : T("맞지 않음", "Not a match"), function (e) {
          var b = e.currentTarget; b.disabled = true;
          D.report(state, g.id, h.seq, h.reported ? "" : "wrong").then(function () { keep = g.id + "|" + h.seq + "|wrong"; signal(id); }, function () { b.disabled = false; b.textContent = T("저장하지 못했습니다", "Could not save"); b.setAttribute("aria-label", pname(h.product) + ", " + b.textContent); });
        }, g.id + "|" + h.seq + "|wrong", pname(h.product) + ", " + (h.reported ? T("되돌리기", "Undo") : T("맞지 않음", "Not a match"))));
    }
    put([crumb("signals", TABS[0][1]), el("p", { "class": "mc-src mc-kind" }, src(g)), h1(tx(g, "title")), missed(g), when(g), tx(g, "summary") ? el("p", { "class": "mc-sum" }, tx(g, "summary")) : null, gaps(g),
      el("div", { "class": "mc-split" }, el("div", null,
        g.stages ? el("section", null, el("h2", null, T("제출 기한", "Submission dates")), stages(g)) : null,
        el("section", null, el("div", { "class": "mc-hd" }, el("h2", null, T("제품 " + N(g.hits.length) + "개", cnt(g.hits.length, "product"))), el("span", { "class": "mc-sub" }, tally(g))), bulk,
          el("ul", { "class": "mc-hits" + (g.stages ? " mc-hits-t" : "") }, g.hits.map(line)),
          g.ended.length ? el("details", { "class": "mc-fold", open: !g.hits.length }, el("summary", null, T("만료·취하 제품 " + N(g.ended.length) + "개", cnt(g.ended.length, "expired or withdrawn product"))), el("ul", { "class": "mc-hits" }, g.ended.map(line))) : null),
        (g.steps || []).length ? el("section", null, el("div", { "class": "mc-hd" }, el("h2", null, T("할 일", "Actions")), el("span", { "class": "mc-sub" }, tx(g, "steps_for"))), el("ol", { "class": "mc-steps" }, g.steps.map(function (s) { return el("li", null, tx(s, "text")); }))) : null,
        el("section", null, el("h2", null, T("근거", "Basis")), el("ul", { "class": "mc-refs" }, (g.refs || [{ text: g.title, text_en: g.title_en, org: g.src, org_en: g.src_en, date: g.published, url: g.url }]).map(function (r) {
          var safe = /^https:\/\//.test(r.url || "");
          return el("li", null, el("b", null, tx(r, "org")), el("div", null, tx(r, "text"), r.date ? el("span", { "class": "mc-sub" }, r.date) : null), safe ? el("a", { "class": "mc-lnk", href: r.url, target: "_blank", rel: "noopener noreferrer" }, T("원문 보기", "Source")) : null);
        })))), noteBox(g))]);
  }
  function noteBox(g) {
    var wide = window.matchMedia("(min-width:1001px)").matches;
    return el("details", { "class": "mc-note", open: wide || open.note, on: { toggle: function (e) { if (!wide) open.note = e.currentTarget.open; } } },
      el("summary", null, el("span", null, T("처리 상태", "Status")), el("b", null, NOTE[g.note.status || "open"])), noteForm(g));
  }
  function noteForm(g) {
    var now = draft && draft.id === g.id ? draft : g.note;
    var f = el("form", { "class": "mc-rail" }), msg = el("p", { "class": "mc-err", role: "alert" });
    add(f, el("fieldset", null, el("legend", null, T("처리 상태", "Status")), Object.keys(NOTE).map(function (k) {
      return el("label", null, el("input", { type: "radio", name: "mc-st", value: k, checked: (now.status || "open") === k, "data-k": "st|" + k }), NOTE[k]);
    })));
    var memo = el("textarea", { id: "mc-memo", "data-k": "st|memo", rows: "3", maxlength: "2000", placeholder: T("변경관리 번호, 조치 내용", "Change control no., action") }); memo.value = now.memo || "";
    f.addEventListener("input", function () { var c = f.querySelector("input:checked"); draft = { id: g.id, status: c ? c.value : "open", memo: memo.value }; });
    var b = el("button", { type: "submit", "class": "mc-btn mc-pri mc-wide", "data-k": "st|save" }, T("기록 저장", "Save"));
    add(f, [el("label", { "class": "mc-lab", "for": "mc-memo" }, T("메모", "Note")), memo, b, msg, g.note.at ? el("p", { "class": "mc-sub" }, g.note.at + T(" 저장", " saved")) : null, el("p", { "class": "mc-sub" }, T("본인만 볼 수 있음", "Visible only to you"))]);
    f.addEventListener("submit", function (e) {
      e.preventDefault(); b.disabled = true; msg.textContent = "";
      var r = f.querySelector("input:checked");
      D.note(state, g.id, { status: r ? r.value : "open", memo: memo.value.trim(), at: today() }).then(function () { draft = null; live.textContent = T("저장했습니다", "Saved"); if (here().v === "signal") { keep = "st|save"; signal(g.id); } },
        function () { b.disabled = false; msg.textContent = T("저장하지 못했습니다", "Could not save"); });
    });
    return f;
  }

  // ── 제품 목록 ─────────────────────────────────────────────
  function norm(s) { return String(s).normalize("NFKC").toLowerCase().replace(/[\s()·\-]/g, ""); }
  function hay(p) {
    return p.hay || (p.hay = [p.name, p.name_en, p.seq].concat(p.actives_en, p.actives.map(function (i) { return i.name; }), p.excipients.map(function (i) { return i.name; })).map(norm).join("\n"));
  }
  var RANK = { yes: 0, ask: 1, ref: 2, no: 3 };
  function rankOf(x) { return x.hit.reported || closed(x.sig) ? 4 : RANK[x.hit.status]; }
  // 해당, 확인 필요, 관련 제품 순. 같은 판정끼리는 자료의 순서를 지킨다.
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
          el("div", null, sigs(p).map(function (x) { return el("div", { "class": "mc-s" }, el("span", { "class": "mc-v mc-v-" + x.hit.status }, VERDICT[x.hit.status]), el("span", null, tx(x.sig, "title"), x.hit.need ? el("span", { "class": "mc-sub" }, tx(x.hit, "need")) : null)); }))));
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
        return el("div", { "class": "mc-on" + (x.sig.stages ? " mc-on-t" : "") }, el("div", null, link("mc-p", "signal", x.sig.id, tx(x.sig, "title")), el("span", { "class": "mc-sub" }, tx(x.sig, "src") + (x.sig.published ? ", " + x.sig.published : "")), basis(x.hit), !D.ended(p) || x.hit.own ? judged(x.hit) : null),
          !D.ended(p) || x.hit.own ? answer(x.sig, x.hit) : null);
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
              : el("p", null, verdict("ask"), el("span", { "class": "mc-sub" }, T("허가 자료에 첨가제 표기 없음", "No excipients listed on the licence")))),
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
