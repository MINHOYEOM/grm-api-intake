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
  var PAGE = 20, SOON = 90, NEW_DAYS = 30;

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
  function basis(h) {
    var lab = { active: T("허가 주성분: ", "Active ingredient on permit: "), excipient: T("허가 첨가제: ", "Excipient on permit: "),
      product: T("품목기준코드 일치: ", "Item code match: "), name: T("제품명과 업체명 일치: ", "Product and firm name match: ") }[h.field] || "";
    return ko("span", "mc-sub", lab + (h.field === "product" ? h.seq : h.text));
  }

  // ── 화면 이동 ─────────────────────────────────────────────
  var TABS = [["signals", T("시그널", "Signals")], ["products", T("제품", "Products")], ["firms", T("관심 업체", "Followed firms")],
    ["saved", T("저장", "Saved")], ["quiz", T("퀴즈", "Quiz")]];
  var TAB_OF = { signals: "signals", signal: "signals", register: "signals", products: "products", product: "products", firms: "firms", saved: "saved", quiz: "quiz" };
  var user, company = null, reg = "wait", state = null, turn = 0;
  var filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE };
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
    show(true);
  }
  function link(cls, v, id, text, k) {
    return el("a", { "class": cls, href: "#" + v, "data-k": k, on: { click: function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault(); go(v, id);
    } } }, text);
  }
  function button(cls, text, fn, k) { return el("button", { type: "button", "class": cls, "data-k": k, on: { click: fn } }, text); }
  var keep = null;   // 저장하는 동안 잠근 칸은 초점을 잃는다 — 다시 그릴 때 돌려줄 자리
  function put(nodes) {
    // 답을 고른 뒤 다시 그려도 키보드 위치를 잃지 않게 한다.
    var k = keep || (document.activeElement && view.contains(document.activeElement) ? document.activeElement.getAttribute("data-k") : null);
    keep = null;
    view.textContent = ""; add(view, nodes);
    if (!k) return;
    var list = view.querySelectorAll("[data-k]");
    for (var i = 0; i < list.length; i++) if (list[i].getAttribute("data-k") === k) { list[i].focus({ preventScroll: true }); return; }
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
    put([h1(T("자료를 불러오지 못했습니다", "Could not load the data")), button("mc-btn", T("다시 시도", "Try again"), retry)]);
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
      settle(moved, view);
    }).catch(function () { if (mine === turn) failed(function () { show(); }); });
  }
  function settle(moved, box) {
    if (!moved) return;
    var h = box.querySelector("h1");
    if (h) h.tabIndex = -1;
    window.scrollTo({ top: 0, behavior: "instant" });
    if (h) h.focus({ preventScroll: true });
  }

  // ── 회사 등록 ─────────────────────────────────────────────
  function register() {
    var mine = turn, seq = 0, timer, list = el("div", { "class": "mc-opts" }), side = el("div", { "class": "mc-side" });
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
            el("b", null, cname(c)), el("span", { "class": "mc-num" }, T("허가 제품 " + N(c.total) + "개", cnt(c.total, "permitted product"))),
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
        var top = groups(s), sigs = top.first.concat(top.fresh, top.due).slice(0, 4);
        var err = el("p", { "class": "mc-err", role: "alert" });
        var ok = button("mc-btn mc-pri mc-wide", T(cname(c) + " 등록", "Register " + cname(c)), function () {
          ok.disabled = true; err.textContent = "";
          D.register(c.id).then(function (r) {
            if (mine !== turn) return;
            company = r.company; reg = "ok"; filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE }; go("signals");
          }).catch(function () { ok.disabled = false; err.textContent = T("등록하지 못했습니다", "Could not register"); });
        });
        side.textContent = "";
        add(side, el("section", { "class": "mc-card" }, el("h2", null, cname(c)),
          facts([[T("정상 제품", "Active products"), N(a)], [T("만료·취하 제품", "Expired or withdrawn"), N(s.products.length - a)],
            s.products.length < s.total ? [T("불러온 제품", "Loaded"), N(s.products.length) + " / " + N(s.total)] : null,
            [T("업체허가번호", "Company permit no."), c.entps.map(function (e) { return e.no; }).join(", ")]]),
          sigs.length ? [el("h3", null, T("바로 확인할 시그널", "Signals to check")), el("ul", { "class": "mc-mini" }, sigs.map(function (g) {
            return el("li", null, el("b", null, tx(g, "title")), el("span", null, cnt(g.hits.length, "product")));
          }))] : null, ok, err));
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
        D.unregister().then(function () { company = null; state = null; if (mine === turn) go("signals"); })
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
  function groups(s) {
    var g = { first: [], fresh: [], due: [], past: [], closed: [] };
    s.signals.forEach(function (x) {
      var open = x.count.yes + x.count.ask + x.count.ref + (x.own ? x.ended.length : 0);   // 회수·처분은 만료·취하 제품에도 남는다
      if (closed(x)) g.closed.push(x);
      else if (open && (x.own || (x.stages && (x.count.ask || x.choose || x.late || x.waiting || x.due)) || (x.due && daysTo(x.due) < 0) || (x.due && x.count.ask))) g.first.push(x);
      else if (open && x.due && !x.stages) g.due.push(x);
      else if (open && x.published && daysTo(x.published) >= -NEW_DAYS) g.fresh.push(x);
      else g.past.push(x);
    });
    var byDue = function (a, b) { return (a.due || "9") < (b.due || "9") ? -1 : 1; };
    var late = function (x) { return x.due && daysTo(x.due) >= 0 ? 0 : x.stages ? 1 : x.own ? 2 : 3; };   // 다음에 올 기한이 맨 앞
    g.first.sort(function (a, b) { return late(a) - late(b) || byDue(a, b); }); g.due.sort(byDue);
    [g.fresh, g.past, g.closed].forEach(function (l) { l.sort(function (a, b) { return (a.published || "") < (b.published || "") ? 1 : -1; }); });
    return g;
  }
  function tally(g) {
    var c = g.count, t = trackOf(g);
    return ["yes", "ask", "ref", "no"].filter(function (k) { return c[k]; }).map(function (k) { return VERDICT[k] + " " + N(c[k]); })
      .concat(g.choose && t ? tx(t, "need") + " " + N(g.choose) : [], g.late ? T("기한 지남 ", "Past due ") + N(g.late) : []).join(" · ");
  }
  function whom(g) {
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
      el("p", { "class": "mc-meta" }, link("mc-lnk", "products", null, T("정상 제품 " + N(act) + "개", cnt(act, "active product"))),
        state.stale ? null : el("span", null, T("", "Checked ") + stamp(state.checked) + T(" 확인", "")),
        el("span", null, T("본인만 볼 수 있음", "Visible only to you")), link("mc-lnk", "register", null, T("회사 바꾸기", "Change company")))), nums), gaps()];
  }
  function home() {
    var g = groups(state), all = g.first.concat(g.fresh, g.due, g.past);
    var ask = all.filter(function (x) { return x.count.ask || x.choose; }).length;
    var soon = all.filter(function (x) { return x.count.yes + x.count.ask && !closed(x) && x.due && daysTo(x.due) >= 0 && daysTo(x.due) <= SOON; }).length;
    var nums = el("dl", { "class": "mc-nums" }, [[ask, T("확인할 시그널", "To confirm"), ask > 0], [g.fresh.length, T("새 시그널", "New")], [soon, T(SOON + "일 안 기한", "Due in " + SOON + " days")]].map(function (x) {
      return el("div", { "class": x[2] ? "mc-hot" : null }, el("dt", null, x[1]), el("dd", null, N(x[0])));
    }));
    var out = [head(state.products.length ? nums : null)];
    if (!state.products.length) { put(out.concat(el("p", { "class": "mc-empty" }, T("식약처 허가 제품 없음", "No products permitted by MFDS")))); return; }
    if (g.first.length) out.push(el("h2", null, T("먼저 확인할 시그널", "Check first")), g.first.map(lead));
    if (g.fresh.length) out.push(el("h2", null, T("새 시그널", "New signals")), el("div", { "class": "mc-two" }, g.fresh.map(function (x) {
      return el("article", { "class": "mc-card mc-new" }, el("p", { "class": "mc-src" }, el("time", { datetime: x.published }, x.published), tx(x, "src")),
        el("h3", null, link("", "signal", x.id, tx(x, "title"))), el("p", null, tx(x, "summary")), whom(x));
    })));
    if (g.due.length) out.push(el("h2", null, T("다가오는 기한", "Upcoming dates")), rows(g.due, true));
    if (g.past.length) out.push(el("h2", null, T("지난 시그널", "Earlier signals")), rows(g.past));
    if (g.closed.length) out.push(el("h2", null, T("처리한 시그널", "Closed signals")), rows(g.closed));
    if (!all.length && !g.closed.length) out.push(el("p", { "class": "mc-empty" }, state.stale ? T("시그널 확인하지 못함", "Signals not checked") : T("걸린 시그널 없음", "No matching signals")));
    put(out);
  }
  function trackOf(g) { return (g.asks || []).filter(function (a) { return a.options.some(function (o) { return o.track; }); })[0]; }
  function when(g) {
    if (g.due) return el("div", { "class": "mc-date" + (daysTo(g.due) < 0 ? " mc-late" : "") }, el("b", null, g.due),
      (g.stages ? T("제품 " + N(g.due_items) + "개", cnt(g.due_items, "product")) : tx(g, "due_label")) + ", " + dday(g.due));
    var q = g.choose && trackOf(g);
    return q ? el("div", { "class": "mc-date mc-pick" }, el("b", null, tx(q, "need")), T("제품 " + N(g.choose) + "개", cnt(g.choose, "product"))) : null;
  }
  function stageRow(x) {
    return el("li", { "class": x.due && daysTo(x.due) < 0 ? "mc-st-past" : null }, x.due ? el("time", { datetime: x.due }, x.due) : el("span", null, "–"),
      el("span", null, tx(x, "label"), x.due ? null : el("span", { "class": "mc-sub" }, tx(x, "due_text"))), el("span", null, x.due ? dday(x.due) : ""));
  }
  // 갈래마다 묶어 모두 보인다 — 어느 품목이 어느 갈래인지 모르므로 대표 기한을 고르지 않는다.
  function stages(g) {
    if (!g.stages) return null;
    var q = trackOf(g);
    var part = q ? q.options.map(function (o) { return [T(o.ko, o.en), g.stages.filter(function (x) { return x.track === o.track; })]; }) : [["", g.stages]];
    return el("div", { "class": "mc-tracks" }, part.map(function (p) {
      return p[1].length ? el("div", null, p[0] ? el("p", { "class": "mc-sub" }, p[0]) : null, el("ol", { "class": "mc-stages" }, p[1].map(stageRow))) : null;
    }));
  }
  function lead(g) {
    var all = g.hits.length ? g.hits : g.ended, few = all.slice(0, 8);
    return el("article", { "class": "mc-lead" }, el("div", { "class": "mc-lead-h" }, el("div", null, el("p", { "class": "mc-src" }, g.due || !g.published ? null : el("time", { datetime: g.published }, g.published), src(g)), el("h3", null, tx(g, "title")), el("p", null, tx(g, "summary"))),
      when(g), link("mc-btn", "signal", g.id, T("근거와 제품 보기", "View basis and products"), "open|" + g.id)),
      el("div", { "class": "mc-lead-b" }, g.choose || g.count.ask ? stages(g) : null, el("p", { "class": "mc-hd" }, el("b", null, T("제품 " + N(all.length) + "개", cnt(all.length, "product"))), el("span", { "class": "mc-sub" }, tally(g))),
        el("ul", { "class": "mc-grid" }, few.map(function (h) { return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), basis(h)), answer(g, h)); })),
        all.length > few.length ? link("mc-lnk", "signal", g.id, T(N(all.length - few.length) + "개 더 보기", N(all.length - few.length) + " more")) : null));
  }
  function rows(list, due) {
    return el("ul", { "class": "mc-rows" }, list.map(function (g) {
      return el("li", null, el("div", { "class": "mc-d" }, due ? [g.due, el("small", null, dday(g.due))] : g.published || g.due),
        el("div", null, link("mc-p", "signal", g.id, tx(g, "title")), el("span", { "class": "mc-sub" }, due ? tx(g, "due_label") : tx(g, "src")), g.note.status && g.note.status !== "open" ? el("span", { "class": "mc-sub" }, NOTE[g.note.status]) : null), whom(g));
    }));
  }

  // ── 답 고르기 — 한 번에 한 질문만 보인다 ───────────────────
  function opt(q, v) { return q.options.filter(function (o) { return o.v === v; })[0]; }
  function chooser(q, label, value, k, save) {
    var s = el("select", { "aria-label": label, "data-k": k }, el("option", { value: "" }, tx(q, "label") + T(" 선택", "?")), q.options.map(function (o) {
      return el("option", { value: o.v, selected: o.v === value }, T(o.ko, o.en));
    }));
    s.addEventListener("change", function () {
      commit(s, k, save(s.value), function () { s.value = value || ""; });
    });
    return s;
  }
  function commit(s, k, done, back) {
    s.disabled = true;
    done.then(function () { keep = k; live.textContent = T("저장했습니다", "Saved"); redraw(); }, function () {
      s.disabled = false; if (back) back();
      live.textContent = T("저장하지 못했습니다", "Could not save");
      if (!s.parentNode.querySelector(".mc-err")) s.parentNode.appendChild(el("span", { "class": "mc-err" }, live.textContent));
    });
  }
  function redraw() { var h = here(); if (!state) return; if (h.v === "signal") signal(h.id); else if (h.v === "product") show(); else if (h.v === "signals") home(); }
  function answer(g, h) {
    if (h.reported) return el("div", { "class": "mc-ans" }, el("span", { "class": "mc-sub" }, T("맞지 않음으로 알림", "Reported as wrong")));
    var box = el("div", { "class": "mc-ans" }, verdict(h.status, h)), done = false;
    h.given.forEach(function (x) { box.appendChild(el("span", { "class": "mc-sub" }, tx(x.q, "label") + " " + T(x.o.ko, x.o.en) + T(", 허가 표기", ", on permit"))); });
    h.asks.forEach(function (q) {
      var o = opt(q, q.value);
      if (done || (h.status === "no" && !o)) return;   // 이미 해당 아님이면 더 묻지 않는다
      box.appendChild(chooser(q, pname(h.product) + ", " + tx(q, "label"), q.value, g.id + "|" + h.seq + "|" + q.id, function (v) { return D.answer(state, g.id, [h.seq], q.id, v); }));
      if (!o || o.hit === false) done = true;
    });
    if (h.deadline) term(g, h, box);
    return box;
  }
  // 대상으로 정해진 품목의 기한 — 갈래를 고르면 그 갈래의 단계마다 날짜와 제출함이 나온다.
  function term(g, h, box) {
    var k = g.id + "|" + h.seq + "|", who = pname(h.product) + ", ";
    var save = function (q, v) { return D.answer(state, g.id, [h.seq], q, v); };
    if (h.track) box.appendChild(chooser(h.track, who + tx(h.track, "label"), h.track.value, k + "track", function (v) { return save("track", v); }));
    if (!h.steps.length) return;
    box.appendChild(el("ol", { "class": "mc-terms" }, h.steps.map(function (s) {
      var x = s.stage, id = k + x.key, own = !s.sent && (!x.due || x.typed), i = null;
      if (own) {
        i = el("input", { type: "date", value: h.typed, "aria-label": who + tx(x, "label"), "data-k": id + "|due" });
        i.addEventListener("change", function () { commit(i, id + "|due", save("due_result", i.value), function () { i.value = h.typed; }); });
      }
      return el("li", { "class": s.sent ? "mc-st-past" : (h.deadline.missed || []).indexOf(x.key) >= 0 ? "mc-st-now" : null },
        el("b", null, s.sent ? T("제출함", "Submitted") : x.due ? x.due + ", " + dday(x.due) : ""), el("span", { "class": "mc-sub" }, tx(x, "label")),
        own && !x.due ? el("span", { "class": "mc-sub" }, tx(x, "due_text")) : null,
        i ? el("label", { "class": "mc-own" }, T("기한 직접 추가", "Add a date"), i) : null,
        el("button", { type: "button", "class": "mc-lnk", "data-k": id, "aria-label": who + tx(x, "label") + ", " + (s.sent ? T("제출함 되돌리기", "Undo submitted") : T("제출함으로 표시", "Mark as submitted")),
          on: { click: function (e) { commit(e.currentTarget, id, save("submitted_" + x.key, s.sent ? "" : "yes")); } } }, s.sent ? T("되돌리기", "Undo") : T("제출함으로 표시", "Mark as submitted")));
    })));
    if (h.deadline.state === "submitted") return;
    if (h.excluded) box.appendChild(el("span", { "class": "mc-sub" }, T("제외 신청함", "Exclusion requested")));
    box.appendChild(button("mc-lnk mc-excl", h.excluded ? T("제외 신청 되돌리기", "Undo exclusion request") : T("제외 신청함으로 표시", "Mark exclusion as requested"), function (e) {
      commit(e.currentTarget, k + "excl", save("exclusion", h.excluded ? "" : "requested"));
    }, k + "excl"));
  }

  // ── 시그널 한 건 ──────────────────────────────────────────
  var NOTE = { open: T("확인 전", "Not started"), doing: T("진행 중", "In progress"), done: T("완료", "Done"), not_applicable: T("해당 없음", "Not applicable") };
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
      bulk = el("div", { "class": "mc-bulk" }, el("span", null, lab), chooser(q, lab + ", " + tx(q, "label"), "", g.id + "|bulk", function (v) { return v ? D.answer(state, g.id, same, q.id, v) : Promise.resolve(); }));
    }
    function line(h) {
      return el("li", null, el("div", null, link("mc-p", "product", h.seq, pname(h.product)), basis(h), h.product.status === "active" ? null : el("span", { "class": "mc-sub" }, pstatus(h.product) + (h.product.ended ? " " + h.product.ended : ""))),
        !D.ended(h.product) || h.own ? answer(g, h) : el("div"),
        button("mc-lnk mc-wrong", h.reported ? T("되돌리기", "Undo") : T("맞지 않음", "Not a match"), function (e) {
          var b = e.currentTarget; b.disabled = true;
          D.report(state, g.id, h.seq, h.reported ? "" : "wrong").then(function () { keep = g.id + "|" + h.seq + "|wrong"; signal(id); }, function () { b.disabled = false; b.textContent = T("저장하지 못했습니다", "Could not save"); });
        }, g.id + "|" + h.seq + "|wrong"));
    }
    put([crumb("signals", TABS[0][1]), el("p", { "class": "mc-src mc-kind" }, src(g)), h1(tx(g, "title")), when(g), tx(g, "summary") ? el("p", { "class": "mc-sum" }, tx(g, "summary")) : null, gaps(g),
      el("div", { "class": "mc-split" }, el("div", null,
        g.stages ? el("section", null, el("h2", null, T("제출 기한", "Submission dates")), stages(g)) : null,
        el("section", null, el("div", { "class": "mc-hd" }, el("h2", null, T("제품 " + N(g.hits.length) + "개", cnt(g.hits.length, "product"))), el("span", { "class": "mc-sub" }, tally(g))), bulk,
          el("ul", { "class": "mc-hits" }, g.hits.map(line)),
          g.ended.length ? el("details", { "class": "mc-fold", open: !g.hits.length }, el("summary", null, T("만료·취하 제품 " + N(g.ended.length) + "개", cnt(g.ended.length, "expired or withdrawn product"))), el("ul", { "class": "mc-hits" }, g.ended.map(line))) : null),
        (g.steps || []).length ? el("section", null, el("div", { "class": "mc-hd" }, el("h2", null, T("할 일", "Actions")), el("span", { "class": "mc-sub" }, tx(g, "steps_for"))), el("ol", { "class": "mc-steps" }, g.steps.map(function (s) { return el("li", null, tx(s, "text")); }))) : null,
        el("section", null, el("h2", null, T("근거", "Basis")), el("ul", { "class": "mc-refs" }, (g.refs || [{ text: g.title, text_en: g.title_en, org: g.src, org_en: g.src_en, date: g.published, url: g.url }]).map(function (r) {
          var safe = /^https:\/\//.test(r.url || "");
          return el("li", null, el("b", null, tx(r, "org")), el("div", null, tx(r, "text"), r.date ? el("span", { "class": "mc-sub" }, r.date) : null), safe ? el("a", { "class": "mc-lnk", href: r.url, target: "_blank", rel: "noopener noreferrer" }, T("원문 보기", "Source")) : null);
        })))), noteForm(g))]);
  }
  function noteForm(g) {
    var f = el("form", { "class": "mc-rail" }), msg = el("p", { "class": "mc-err", role: "alert" });
    add(f, el("fieldset", null, el("legend", null, T("처리 상태", "Status")), Object.keys(NOTE).map(function (k) {
      return el("label", null, el("input", { type: "radio", name: "mc-st", value: k, checked: (g.note.status || "open") === k, "data-k": "st|" + k }), NOTE[k]);
    })));
    var memo = el("textarea", { id: "mc-memo", rows: "3", maxlength: "2000" }); memo.value = g.note.memo || "";
    var b = el("button", { type: "submit", "class": "mc-btn mc-pri mc-wide", "data-k": "st|save" }, T("기록 저장", "Save"));
    add(f, [el("label", { "class": "mc-lab", "for": "mc-memo" }, T("메모", "Note")), memo, b, msg, g.note.at ? el("p", { "class": "mc-sub" }, g.note.at + T(" 저장", " saved")) : null, el("p", { "class": "mc-sub" }, T("본인만 볼 수 있음", "Visible only to you"))]);
    f.addEventListener("submit", function (e) {
      e.preventDefault(); b.disabled = true; msg.textContent = "";
      var r = f.querySelector("input:checked");
      D.note(state, g.id, { status: r ? r.value : "open", memo: memo.value.trim(), at: today() }).then(function () { live.textContent = T("저장했습니다", "Saved"); if (here().v === "signal") { keep = "st|save"; signal(g.id); } },
        function () { b.disabled = false; msg.textContent = T("저장하지 못했습니다", "Could not save"); });
    });
    return f;
  }

  // ── 제품 목록 ─────────────────────────────────────────────
  function key(s) { return String(s).normalize("NFKC").toLowerCase().replace(/[\s()·\-]/g, ""); }
  function hay(p) {
    return p.hay || (p.hay = [p.name, p.name_en, p.seq].concat(p.actives_en, p.actives.map(function (i) { return i.name; }), p.excipients.map(function (i) { return i.name; })).map(key).join("\n"));
  }
  function products() {
    var all = state.products, count = { active: 0, expired: 0, withdrawn: 0, unknown: 0 }, ex = {};
    all.forEach(function (p) { count[p.status]++; p.excipients.forEach(function (i) { ex[i.name] = (ex[i.name] || 0) + 1; }); });
    var lab = [T("제품", "Product"), T("주성분", "Active ingredient"), T("허가", "Permit"), T("시그널", "Signals")];
    var heads = el("div", { "class": "mc-lh", "aria-hidden": "true" }, lab.map(function (t) { return el("span", null, t); }));
    var body = el("ul", { "class": "mc-list" }), foot = el("div", { "class": "mc-page" }), res = el("p", { "class": "mc-sub mc-res" });
    function sigs(p) { return state.bySeq[p.seq] || []; }
    var RANK = { ask: 0, yes: 1, ref: 2, no: 3 };
    function rank(p) { return sigs(p).reduce(function (m, x) { return Math.min(m, x.hit.reported || closed(x.sig) ? 4 : RANK[x.hit.status]); }, 9); }
    function draw(focusAt) {
      var words = filter.q.split(/\s+/).map(key).filter(Boolean);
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
            p.permit_date ? el("span", { "class": "mc-sub" }, T("허가 ", "Permitted ") + p.permit_date) : null,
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
      var hits = state.bySeq[seq] || [];
      function mark(field, name) { return hits.filter(function (x) { return x.hit.field === field && (x.hit.names || []).indexOf(name) >= 0; }); }
      function sigline(x) {
        return el("div", { "class": "mc-on" }, el("div", null, link("mc-p", "signal", x.sig.id, tx(x.sig, "title")), el("span", { "class": "mc-sub" }, tx(x.sig, "src") + (x.sig.published ? ", " + x.sig.published : "")), basis(x.hit)),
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
          el("section", null, el("h2", null, T("주성분", "Active ingredients")), el("table", { "class": "mc-tb" }, el("thead", null, el("tr", null, [T("성분", "Ingredient"), T("분량", "Amount"), T("규격", "Standard")].map(function (t) { return el("th", { scope: "col" }, t); }))),
            el("tbody", null, mats.map(function (m) { return el("tr", null, el("th", { scope: "row", lang: EN ? "ko" : null }, m.name), ko("td", "", [m.per && m.per + " 중", m.amount].filter(Boolean).join(" ") || "–"), ko("td", "", m.spec || "–")); })))),
          el("section", null, el("h2", null, p.excipients_known ? T("첨가제 " + N(ex.length) + "개", cnt(ex.length, "excipient")) : T("첨가제", "Excipients")),
            p.excipients_known ? el("ul", { "class": "mc-ex" }, ex.map(function (x) { return el("li", null, el("div", null, ko("b", "", x.i.name), x.i.codes.length ? el("small", null, x.i.codes.join(", ")) : null), x.m.length ? el("span", { "class": "mc-sub" }, T("시그널 " + x.m.length, cnt(x.m.length, "signal"))) : null); }))
              : el("p", null, verdict("ask"), el("span", { "class": "mc-sub" }, T("허가 자료에 첨가제 표기 없음", "No excipients listed on the permit")))),
          p.history.length ? el("section", null, el("h2", null, T("변경 이력", "Change history")), hist(p.history.slice(0, 5)),
            p.history.length > 5 ? el("details", { "class": "mc-fold" }, el("summary", null, T("이전 " + N(p.history.length - 5) + "건", N(p.history.length - 5) + " earlier")), hist(p.history.slice(5))) : null) : null),
          el("aside", null, el("h2", null, T("허가사항", "Permit")), facts([[T("업체", "Company"), p.entp], [T("품목기준코드", "Item code"), p.seq], [T("허가일", "Permitted"), p.permit_date], [T("변경일", "Last changed"), p.change_date],
            [T("성상", "Appearance"), p.chart], [T("저장방법", "Storage"), p.storage], [T("유효기간", "Shelf life"), p.valid_term], [T("포장단위", "Pack"), p.pack], [T("위탁제조업체", "Contract manufacturer"), p.contract]]),
            docs.length ? [el("h2", null, T("식약처 원문", "MFDS documents")), el("ul", { "class": "mc-docs" }, docs.map(function (d) {
              return el("li", null, el("span", null, d[1]), el("a", { "class": "mc-lnk", href: p.docs[d[0]], target: "_blank", rel: "noopener noreferrer", "aria-label": d[1] + " PDF" }, T("PDF 보기", "PDF")));
            }))] : null))]);
      settle(moved, view);
    }).catch(function () { if (mine === turn) failed(function () { show(); }); });
  }

  // ── 시작 ──────────────────────────────────────────────────
  function loadRegistration() {
    var who = user; reg = "wait"; show();
    D.registration().then(function (r) { if (who !== user) return; company = r && r.company; reg = "ok"; show(); }, function () { if (who !== user) return; reg = "error"; show(); });
  }
  adopt();
  window.addEventListener("popstate", function () { show(true); });
  D.onSession(function (u) {
    if (u && user && u.id === user.id) return;
    // 로그아웃하거나 계정이 바뀌면 앞사람의 화면과 기억을 먼저 비운다.
    user = u; company = null; state = null; reg = "wait"; D.clear();
    filter = { q: "", ex: "", st: "active", sort: "signal", n: PAGE };
    view.textContent = ""; live.textContent = "";
    if (u) loadRegistration(); else show();
  });
  if (user === undefined) show();
})();
