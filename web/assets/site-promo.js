/* 홍보 카드 — 오른쪽 아래에 뜨는 비모달 카드(배경을 막지 않는다). 내용·기간·언어별 문안은 전부
   같은 폴더의 site-promo.json 한 곳. 언어 칸(ko·en)이 id·until 을 따로 가지면 그 언어만 다른 캠페인이다.
   언어 칸에 sheet(제목·문장 목록)가 있으면 조항 탭 대신 그 종이 한 장을 보인다. 다음 캠페인은 그 파일(id·until·문안)만 바꾼다 — 이 코드는
   한글·영문 문장을 하나도 갖지 않으므로(언어는 <html lang> 으로 JSON 의 ko/en 칸을 고른다) 페이지
   HTML 에는 스크립트 태그 한 줄만 있다.
   ★닫기 의미: × · Esc = 이번 페이지 보기만. 오늘 하루 보지 않기 = 24시간(localStorage).
     다시 보지 않기 = 영구(localStorage). 기억 키는 캠페인 id 별이라 새 캠페인은 다시 뜬다.
   ★storage 는 사생활 모드에서 접근 자체가 던진다 — try/catch, 기억을 못 할 뿐 화면은 정상.
   ★이미 구독한 브라우저(grm-sub-ok)·운영자 브라우저(grm-op)에는 띄우지 않는다.
   ★until(KST) 은 빌드 시각이 아니라 방문 시각으로 판정한다(빌드 결정론).
   ★모바일(<560px)은 컴팩트 — 본문 가림·침입형 전면 광고 감점을 피하려고 바인더를 뺀다. */
(function () {
  "use strict";
  var DAY = 24 * 3600 * 1000;
  var DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
  var ID_RE = /^[a-z0-9_][a-z0-9_-]{5,63}$/;

  function todayKST() { return new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10); }
  function sget(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } }
  function sset(k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* 기억만 못 한다 */ } }
  // 구독한 브라우저·운영자
  function known() { return !!sget("grm-sub-ok") || sget("grm-op") === "1"; }
  function sitePath(p) { return typeof p === "string" && p.charAt(0) === "/" && p.charAt(1) !== "/"; }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }
  // "줄\n줄" -> 줄 <br> 줄 (textContent 만 쓴다 — 문안에 HTML 을 허용하지 않는다)
  function lines(node, text) {
    String(text).split("\n").forEach(function (s, i) {
      if (i) node.appendChild(document.createElement("br"));
      node.appendChild(document.createTextNode(s));
    });
  }
  // "문장 {강조} 문장" -> 강조 구간만 <span class=mk>
  function marked(node, text) {
    String(text).split(/(\{[^}]*\})/).forEach(function (s) {
      if (!s) return;
      if (s.charAt(0) === "{" && s.charAt(s.length - 1) === "}") node.appendChild(el("span", "mk", s.slice(1, -1)));
      else node.appendChild(document.createTextNode(s));
    });
  }

  function valid(c, lang) {
    var t = c && c[lang];
    var ok = t && ID_RE.test(t.id || c.id || "") && DATE_RE.test(t.until || c.until || "")
      && typeof t.headline === "string" && t.headline && typeof t.go === "string" && t.go;
    if (!ok) return false;
    if (t.sheet) return sitePath(t.go_path) && Array.isArray(t.sheet.items) && t.sheet.items.length > 0;
    return Array.isArray(c.clauses) && c.clauses.length > 0
      && c.clauses.every(function (x) { return sitePath(x.path) && Array.isArray(x.terms); });
  }

  var CSS =
    ".grm-promo{--pe:cubic-bezier(.2,.75,.25,1);position:fixed;right:28px;bottom:28px;width:432px;max-width:calc(100vw - 24px);z-index:70;" +
    "background:var(--canvas,#FAF9F5);border:1px solid var(--line-2,#DCD3C7);border-radius:20px;padding:26px 24px 16px;color:var(--body,#3D3D3A);font-family:var(--sans);" +
    "box-shadow:0 30px 60px -28px rgba(20,20,19,.45),0 2px 6px rgba(20,20,19,.06);transform-origin:100% 100%;animation:grmPromoRise .55s var(--pe);word-break:keep-all}" +
    ".grm-promo *{box-sizing:border-box}" +
    ".grm-promo[hidden]{display:none}" +
    "@keyframes grmPromoRise{from{opacity:0;transform:translateY(28px) scale(.97)}to{opacity:1;transform:none}}" +
    ".grm-promo .x{position:absolute;top:14px;right:14px;width:32px;height:32px;border:0;border-radius:50%;background:transparent;color:var(--muted,#65635D);font-size:20px;line-height:1;cursor:pointer;z-index:3}" +
    ".grm-promo .x:hover{background:var(--soft,#F5F0E8);color:var(--ink,#141413)}" +
    ".grm-promo .x:focus-visible,.grm-promo a:focus-visible,.grm-promo button:focus-visible{outline:2px solid var(--coral,#AD5434);outline-offset:2px}" +
    ".grm-promo h2{margin:0;padding-right:30px;color:var(--ink,#141413);font-size:26px;font-weight:800;letter-spacing:-.045em;line-height:1.18}" +
    ".grm-promo .lede{margin:10px 0 0;font-size:14px;line-height:1.6;color:var(--muted,#65635D)}" +
    ".grm-promo .binder{position:relative;margin-top:20px;padding-right:44px}" +
    ".grm-promo .binder::before,.grm-promo .binder::after{content:\"\";position:absolute;inset:0 44px 0 0;background:#fff;border:1px solid var(--line-2,#DCD3C7);border-radius:10px}" +
    ".grm-promo .binder::before{transform:rotate(-2.4deg) translate(-4px,6px);background:var(--card,#EFE9DE)}" +
    ".grm-promo .binder::after{transform:rotate(1.3deg) translate(3px,3px);background:var(--soft,#F5F0E8)}" +
    ".grm-promo .sheet{position:relative;z-index:2;background:#fff;border:1px solid var(--line-2,#DCD3C7);border-radius:10px;padding:16px 18px 14px;min-height:250px;box-shadow:0 1px 0 rgba(20,20,19,.04),0 14px 30px -18px rgba(20,20,19,.35)}" +
    ".grm-promo .ref{display:flex;flex-direction:column;gap:2px}" +
    ".grm-promo .ref strong{white-space:nowrap;font-size:26px;font-weight:800;color:var(--ink,#141413);letter-spacing:-.04em;font-variant-numeric:tabular-nums}" +
    ".grm-promo .ref span{font-size:12.5px;color:var(--muted,#65635D)}" +
    ".grm-promo .ko{margin:10px 0 0;font-size:15px;line-height:1.7;color:var(--ink,#141413)}" +
    ".grm-promo .en{margin:8px 0 0;font-family:var(--serif);font-size:13px;line-height:1.55;color:var(--muted,#65635D);padding-left:10px;border-left:2px solid var(--line-2,#DCD3C7)}" +
    ".grm-promo .en.solo{margin-top:10px;padding-left:0;border-left:0;font-size:15px;line-height:1.65;color:var(--ink,#141413)}" +
    ".grm-promo .mk{background:linear-gradient(transparent 52%,#FFE27A 52%,#FFE27A 92%,transparent 92%) no-repeat;background-size:0% 100%;font-weight:700;padding:0 1px}" +
    ".grm-promo .sheet.on .mk{animation:grmPromoSweep .7s .35s var(--pe) forwards}" +
    "@keyframes grmPromoSweep{to{background-size:100% 100%}}" +
    ".grm-promo .terms{display:flex;gap:6px 10px;flex-wrap:wrap;margin-top:12px}" +
    ".grm-promo .terms a{font-size:12px;color:var(--coral-2,#A14B30);text-decoration:none;border-bottom:1px solid currentColor;padding-bottom:1px}" +
    ".grm-promo .terms em{font-style:normal;font-size:12px;color:var(--muted,#65635D)}" +
    ".grm-promo .swap{animation:grmPromoFade .35s var(--pe)}" +
    "@keyframes grmPromoFade{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}" +
    ".grm-promo .tabs{position:absolute;top:10px;right:0;display:flex;flex-direction:column;gap:5px;z-index:1}" +
    ".grm-promo .tabs button{width:52px;height:38px;border:1px solid var(--line-2,#DCD3C7);border-left:0;border-radius:0 9px 9px 0;background:var(--card,#EFE9DE);color:var(--muted,#65635D);font:700 13px/1 var(--sans);text-align:right;padding:0 10px 0 0;cursor:pointer;transition:background .15s,color .15s,width .2s var(--pe)}" +
    ".grm-promo .tabs button small{display:block;font-size:9.5px;font-weight:600;opacity:.75;margin-bottom:2px}" +
    ".grm-promo .tabs button:hover{color:var(--ink,#141413);width:56px}" +
    ".grm-promo .tabs button[aria-selected=true]{background:#fff;color:var(--ink,#141413);width:56px;box-shadow:2px 0 0 var(--coral,#AD5434) inset}" +
    ".grm-promo .tabs .more{width:52px;white-space:nowrap;padding:6px 10px 0 0;font-size:10.5px;color:var(--muted,#65635D);text-align:right;line-height:1.35}" +
    ".grm-promo .acts{display:flex;gap:8px;margin-top:20px}" +
    ".grm-promo .acts a{flex:1;display:flex;align-items:center;justify-content:center;height:46px;border-radius:999px;font-weight:700;font-size:14.5px;text-decoration:none;cursor:pointer;transition:transform .15s var(--pe),background .15s}" +
    ".grm-promo .acts .go{background:var(--ink,#141413);color:#fff}.grm-promo .acts .go:hover{background:#2a2a28;transform:translateY(-1px)}" +
    ".grm-promo .acts .sub{background:var(--coral,#AD5434);color:#fff}.grm-promo .acts .sub:hover{background:var(--coral-2,#A14B30);transform:translateY(-1px)}" +
    ".grm-promo .later{display:flex;justify-content:space-between;margin-top:12px;font-size:12.5px}" +
    ".grm-promo .later button{border:0;background:none;padding:2px 0;font:inherit;color:var(--muted,#65635D);cursor:pointer}" +
    ".grm-promo .later button:hover{color:var(--ink,#141413);text-decoration:underline}" +
    // 종이 한 장짜리(sheet) 카드 — 탭 자리를 비우고 버튼 모서리는 8px
    ".grm-promo.one .binder{padding-right:0}.grm-promo.one .binder::before,.grm-promo.one .binder::after{right:0}.grm-promo.one .sheet{min-height:0}.grm-promo.one .acts a{border-radius:8px}" +
    ".grm-promo.one .ref strong{white-space:normal;font-size:18px}" +
    ".grm-promo .qk{display:flex;gap:10px;margin:13px 0 0;padding:0;font-size:14.5px;line-height:1.55;color:var(--ink,#141413)}" +
    ".grm-promo .qk i{flex:none;width:15px;height:15px;margin-top:4px;border:1.5px solid var(--muted,#65635D);border-radius:3px}" +
    "@media (max-width:559px){.grm-promo{left:12px;right:12px;bottom:12px;width:auto;max-width:none;padding:22px 18px 14px}" +
    ".grm-promo h2{font-size:22px}.grm-promo .binder{display:none}.grm-promo .acts{margin-top:16px}" +
    // 모바일에서는 우측 하단 마스코트·맨위로 버튼보다 위에 둔다
    "}" +
    "@media (prefers-reduced-motion:reduce){.grm-promo,.grm-promo *,.grm-promo *::before,.grm-promo *::after{animation-duration:.01ms!important;animation-delay:0s!important;transition:none!important}.grm-promo .mk{background-size:100% 100%}}";

  function run(c) {
    var lang = /^en/i.test(document.documentElement.lang || "") ? "en" : "ko";
    if (!valid(c, lang)) return;
    var id = c[lang].id || c.id;
    if (todayKST() > (c[lang].until || c.until)) return;
    if (known()) return;
    var path = location.pathname;
    var skip = (Array.isArray(c.skip_paths) ? c.skip_paths : []).concat(c[lang].skip_paths || []);
    for (var i = 0; i < skip.length; i++) {
      if (path.indexOf(skip[i]) === 0 || path.indexOf("/en" + skip[i]) === 0) return;
    }
    var kNever = id + ".never", kToday = id + ".today";
    if (sget(kNever) === "1") return;
    var until = parseInt(sget(kToday) || "0", 10);
    if (until && Date.now() < until) return;

    var T = c[lang], pre = lang === "en" ? "/en" : "";
    var timer = 0, shown = false, waiting = false, pop = null;

    // 익명 카운터 — base.html 의 RUM 파이프(window.GRM_RUM_UI)가 있을 때만. 새 외부 스크립트·DB 어휘 없음
    // (기존 'view' 종류에 고정 id 로 싣는다: promo-shown·promo-clause·promo-case·promo-sub·promo-today·promo-never).
    function rum(id) { try { if (typeof window.GRM_RUM_UI === "function") window.GRM_RUM_UI("view", pop, id); } catch (e) { /* 계측 실패는 화면과 무관 */ } }

    function build() {
      var style = el("style"); style.textContent = CSS; document.head.appendChild(style);
      pop = el("aside", T.sheet ? "grm-promo one" : "grm-promo");
      pop.setAttribute("role", "dialog");
      pop.setAttribute("aria-label", T.label || T.headline.replace(/\n/g, " "));
      var x = el("button", "x", "×"); x.type = "button"; x.setAttribute("aria-label", T.close || "Close");
      pop.appendChild(x);
      var h = el("h2"); lines(h, T.headline); pop.appendChild(h);
      pop.appendChild(el("p", "lede", T.lede));

      var sheet = el("div", "sheet"), go = el("a", "go", T.go), sub = el("a", "sub", T.subscribe);
      var tabs = [];
      var binder = el("div", "binder");
      binder.appendChild(sheet);
      pop.appendChild(binder);
      if (T.sheet) paper(); else annexes();

      function paper() {
        var ref = el("div", "ref");
        ref.appendChild(el("strong", "", T.sheet.title)); ref.appendChild(el("span", "", T.sheet.note));
        sheet.appendChild(ref);
        T.sheet.items.forEach(function (q) {
          var p = el("p", "qk"); p.appendChild(el("i")); p.appendChild(el("span", "", q)); sheet.appendChild(p);
        });
        go.href = pre + T.go_path;
      }

      function annexes() {
      var tabbar = el("div", "tabs");
      tabbar.setAttribute("role", "tablist"); tabbar.setAttribute("aria-label", T.tablist_label || "");
      c.clauses.forEach(function (cl, idx) {
        var b = el("button"); b.type = "button"; b.setAttribute("role", "tab");
        b.appendChild(el("small", "", T.tab_small || T.tablist_label || "")); b.appendChild(document.createTextNode(cl.annex));
        b.addEventListener("click", function () { pick(idx); });
        tabs.push(b); tabbar.appendChild(b);
      });
      if (T.more) { var more = el("div", "more"); lines(more, T.more); tabbar.appendChild(more); }
      binder.appendChild(tabbar);
      pick(0);
      }

      function pick(i) {
        var cl = c.clauses[i];
        tabs.forEach(function (t, k) { t.setAttribute("aria-selected", String(k === i)); });
        while (sheet.firstChild) sheet.removeChild(sheet.firstChild);
        var sw = el("div", "swap"), ref = el("div", "ref");
        ref.appendChild(el("strong", "", cl.ref)); ref.appendChild(el("span", "", lang === "en" ? cl.en_sec : cl.ko_sec));
        sw.appendChild(ref);
        if (T.bilingual) {
          var k = el("p", "ko"); marked(k, cl.ko); sw.appendChild(k);
          var e = el("p", "en"); marked(e, cl.en); sw.appendChild(e);
        } else {
          var e2 = el("p", "en solo"); marked(e2, cl.en); sw.appendChild(e2);
        }
        var tm = el("div", "terms"); tm.appendChild(el("em", "", T.terms_label));
        cl.terms.forEach(function (t) {
          var a = el("a", "", t[lang]); a.href = pre + "/glossary/" + t.id + "/"; tm.appendChild(a);
        });
        sw.appendChild(tm); sheet.appendChild(sw);
        sheet.classList.remove("on"); void sheet.offsetWidth; sheet.classList.add("on");
        go.href = pre + cl.path;
      }
      var acts = el("div", "acts");
      go.addEventListener("click", function () { rum(T.sheet ? "promo-case" : "promo-clause"); });
      sub.href = pre + "/#subscribe";
      sub.addEventListener("click", function (ev) {
        rum("promo-sub");
        var box = document.getElementById("subscribe");
        if (box) {
          ev.preventDefault();
          var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
          box.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
          close();
        }
      });
      acts.appendChild(go); acts.appendChild(sub); pop.appendChild(acts);

      var later = el("div", "later");
      var bt = el("button", "", T.later_today); bt.type = "button";
      var bn = el("button", "", T.later_never); bn.type = "button";
      bt.addEventListener("click", function () { sset(kToday, String(Date.now() + DAY)); rum("promo-today"); close(); });
      bn.addEventListener("click", function () { sset(kNever, "1"); rum("promo-never"); close(); });
      later.appendChild(bt); later.appendChild(bn); pop.appendChild(later);
      x.addEventListener("click", close);
      document.body.appendChild(pop);
    }

    function close() {
      if (pop && pop.parentNode) pop.parentNode.removeChild(pop);
      pop = null;
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      clearTimeout(timer);
    }
    // sheet 카드는 구독 칸과 같은 자료를 말한다 — 칸이 화면에 보이는 동안에는 띄우지 않고, 떠 있던 카드도 비켜 둔다.
    // 조항 카드는 화면 폭을 다 쓰는 휴대폰(<560px)에서만 비킨다 — 영문 첫 화면에서 이메일 칸을 덮었다.
    function boxSeen() {
      if (!T.sheet && window.innerWidth >= 560) return false;
      var boxes = document.querySelectorAll(".grm-inl,.subscribe");
      for (var i = 0; i < boxes.length; i++) {
        var r = boxes[i].getBoundingClientRect();
        if (r.height > 0 && r.top < window.innerHeight && r.bottom > 0) return true;
      }
      return false;
    }
    function onKey(ev) { if (pop && (ev.key === "Escape" || ev.key === "Esc") && !ev.defaultPrevented) close(); }
    function show() {
      if (shown) return;
      if (boxSeen()) { waiting = true; return; }
      shown = true;
      clearTimeout(timer);
      // 카드가 뜨기 전 몇 초 사이에 구독을 마쳤을 수 있다
      if (!document.body || known()) { close(); return; }
      build();
      document.addEventListener("keydown", onKey);
      rum("promo-shown");
    }
    function onScroll() {
      if (pop) { pop.style.visibility = boxSeen() ? "hidden" : ""; return; }
      var y = window.pageYOffset || document.documentElement.scrollTop || 0;
      if (waiting || y >= (c.show_after_scroll_px || 400)) show();
    }
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    timer = setTimeout(show, c.show_after_ms || 4000);
  }

  if (typeof fetch !== "function") return;
  // no-cache = 매번 재검증(ETag) — 캠페인을 바꾸거나 끈 배포가 곧바로 반영된다.
  fetch("/assets/site-promo.json", { cache: "no-cache" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (c) { if (c && c.id) run(c); })
    .catch(function () { /* 설정이 없거나 깨졌으면 아무것도 띄우지 않는다 */ });
})();
