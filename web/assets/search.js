/* [전역 검색 2026-11-12 · 대표 확정안 3] 검색 결과 화면(/search/?q=) — 정적·무의존(vanilla).
 *  1) 가장 가까운 답 한 칸: assets/lookup*.json(빌드 파생 — 용어·업체·조항)에서 이름 일치로
 *     한 건을 고른다. 한국어 품질: 공백·기호 무시 비교, 한글 초성 검색(ㅊㅈㅅ → 청정실),
 *     영문·약어·동의어 일치. 비용 0(정적 파일).
 *  2) 지적 문장: findings_search RPC 본문 전용 모드(p_text_only). 용어가 답이면 그 용어의
 *     사례 검색어(용어 페이지의 사례 수와 같은 기준)로, 초성 검색이면 답의 이름으로 찾는다.
 *     첫 호출이 서버 시간 제한(57014)에 걸리는 일이 있어 간격을 두고 두 번 더 시도하고,
 *     그래도 실패하면 '다시 시도' 버튼을 낸다(11-12 라이브: 첫 검색 두 번 연속 실패 실측).
 *  3) 필터 두 묶음(기관·문서 종류)은 응답 집계로 그리고, 나머지 조건은 '상세 필터'(기존
 *     지적 문장 검색 화면)로 넘긴다. 값은 전부 textContent 로 넣는다(innerHTML 미사용). */
(function () {
  "use strict";
  // [11-15 DB 무응답] DB 가 응답하지 않으면 fetch 가 20초 넘게(때로 끝없이) 걸려 화면이 '불러오는 중'에
  // 멈췄다. 공개 RPC 호출은 15초에 끊어 각 화면의 기존 실패 처리(오류 안내·다시 시도)로 넘긴다.
  function _fetchT(u, o, ms) {
    o = o || {};
    if (typeof AbortController === "function" && !o.signal) {   // 자기 상한을 가진 호출(o.signal)은 그대로
      var c = new AbortController();
      var t = setTimeout(function () { c.abort(); }, ms || o.timeoutMs || 15000);
      o.signal = c.signal;
    }
    return fetch(u, o).then(function (r) { clearTimeout(t); return r; },
                            function (e) { clearTimeout(t); throw e; });
  }
  var _t = function (s, v) {
    var d = window.GRM_I18N, r = (d && Object.prototype.hasOwnProperty.call(d, s)) ? d[s] : s;
    return v ? r.replace(/\{(\w+)\}/g, function (m, k) {
      if (k === "s" && !Object.prototype.hasOwnProperty.call(v, "s")) {
        var pn = v.n;
        return (pn === 1 || pn === "1") ? "" : "s";
      }
      return Object.prototype.hasOwnProperty.call(v, k) ? String(v[k]) : m; }) : r;
  };
  var _isEn = (typeof document !== "undefined"
    && (document.documentElement.lang || "ko") !== "ko");
  var _HANGUL = /[가-힣]/;
  // [2026-12-23] 지적 끝에 붙은 FDA 회신 주소는 화면에서만 뺀다(저장된 글은 그대로). 정본 = grm_i18n.hide_reply_address.
  var _ZIP = /(?:^|[^A-Za-z])(?:[A-Z]{2}|Maryland|Washington|California|Texas|Florida|Georgia|Michigan|Pennsylvania|Illinois|Colorado),? [0-9]{5}(?![0-9])/g;
  var _REPLY_HEAD = /^[^.]{0,40}\b(?:[Rr]esponse|[Rr]eply|[Cc]orrespondence)\b[^.]*\b(?:addressed|sent|emailed|mailed|directed|submitted)\b|^Please send your (?:reply|response)\b|^[^.]{0,30}(?:회신|답변|답신|서신)/;
  var _noAddr = function (text) {
    var base = Math.max(0, text.length - 1000), tail = text.slice(base);
    var m, z = -1, end = 0, at = -1, start = /[.!?:”")]\s+(?=[A-Z가-힣“])/g;
    _ZIP.lastIndex = 0;
    while ((m = _ZIP.exec(tail))) { z = m.index; end = _ZIP.lastIndex; }
    if (z < 0 || /21 CFR|failed to|violat|위반|미흡|실패/i.test(tail.slice(end))) return text;
    while ((m = start.exec(tail)) && start.lastIndex < z) {
      var s = tail.slice(start.lastIndex);
      if (z - start.lastIndex <= 520 && _REPLY_HEAD.test(s.slice(0, 200))
        && /Food (?:and|&) Drug|@fda\.hhs\.gov/.test(s)) at = start.lastIndex;
    }
    return at < 0 ? text : text.slice(0, base + at).trim();
  };
  var _bodyText = function (row) {
    var ko = _noAddr(String((row && row.finding_text_ko) || "").trim());
    var orig = _noAddr(String((row && row.finding_text) || "").trim());
    return _isEn ? (orig || ko) : (ko || orig);
  };
  var _altText = function (row) {
    var ko = _noAddr(String((row && row.finding_text_ko) || "").trim());
    var orig = _noAddr(String((row && row.finding_text) || "").trim());
    if (!ko || !orig) return "";
    if (_isEn && _HANGUL.test(orig)) return "";
    return _isEn ? ko : orig;
  };
  var _DOC_PAGES = null;
  var _docPagesPromise = null;
  function _fetchDocPages(assetRoot) {
    if (_docPagesPromise) return _docPagesPromise;
    _docPagesPromise = fetch(assetRoot + "assets/doc-pages.json")
      .then(function (r) {
        if (!r.ok) throw new Error("doc-pages " + r.status);
        return r.json();
      })
      .then(function (data) {
        if (!data || data.schema !== "grm-doc-pages/v1" ||
            !Array.isArray(data.document_ids)) return null;
        var map = {};
        data.document_ids.forEach(function (id) { if (id) map[id] = id; });
        var odd = data.slug_by_document_id;
        if (odd && typeof odd === "object") {
          Object.keys(odd).forEach(function (id) { if (odd[id]) map[id] = odd[id]; });
        }
        if (_isEn && Array.isArray(data.ko_only_document_ids)) {
          data.ko_only_document_ids.forEach(function (id) { delete map[id]; });
        }
        _DOC_PAGES = map;
        return map;
      })
      .catch(function () { return null; });
    return _docPagesPromise;
  }
  function _docPageHref(root, documentId) {
    var id = String(documentId || "");
    var slug = (id && _DOC_PAGES) ? _DOC_PAGES[id] : "";
    if (!slug) return "";
    return root + "findings/doc/" + encodeURIComponent(slug) + "/";
  }
  var cfg = document.getElementById("grm-search-cfg");
  if (!cfg) return;
  var URL_ = (cfg.getAttribute("data-url") || "").replace(/\/$/, "");
  var KEY = cfg.getAttribute("data-key") || "";
  var ROOT = cfg.getAttribute("data-root") || "";
  var ASSET_ROOT = cfg.getAttribute("data-asset-root") || "";
  var LOOKUP = cfg.getAttribute("data-lookup") || "";

  var $ = function (id) { return document.getElementById(id); };
  var input = $("sr-q"), bestEl = $("sr-best"), hitsEl = $("sr-hits"), noteEl = $("sr-note"), fixEl = $("sr-fix");
  var hitsH = $("sr-hits-h"), allA = $("sr-all"), advA = $("sr-adv");
  var moreEl = $("sr-more"), pillsEl = $("sr-pills");
  var fAgency = $("sr-f-agency"), fSource = $("sr-f-source"), fPeriod = $("sr-f-period"), fSort = $("sr-f-sort");
  var goBtn = $("sr-go"), progEl = $("sr-prog");

  // ── [검색 로딩 2026-11-15] 진행 표시 ───────────────────────────────────────
  // 진행 중: 단추 글자 '검색 중' + 입력창 아래 진행선. 0.4초가 넘으면 결과 자리에 자리 표시
  // 세 줄(그보다 빨리 오면 자리 표시 없이 바로 결과 — 깜빡임 방지). 단추는 잠그지 않는다
  // (느릴 때 검색어를 고쳐 다시 보낼 수 있어야 한다). runSeq = 늦게 온 옛 응답을 버리는 표.
  var SLOW_MS = 400, slowTimer = null, runSeq = 0;
  function setBusy(on) {
    if (goBtn) {
      goBtn.textContent = on ? _t("검색 중") : _t("검색");
      goBtn.classList.toggle("is-busy", on);
    }
    if (progEl) progEl.classList.toggle("on", on);
    hitsEl.setAttribute("aria-busy", on ? "true" : "false");
    clearTimeout(slowTimer);
    if (on) {
      slowTimer = setTimeout(function () {
        if (hitsEl.childNodes.length) return;
        for (var i = 0; i < 3; i++) {
          var li = el("li", "sr-sk");
          li.setAttribute("aria-hidden", "true");
          li.appendChild(el("span")); li.appendChild(el("span")); li.appendChild(el("span"));
          hitsEl.appendChild(li);
        }
      }, SLOW_MS);
    }
  }
  function noteBox(kind) {
    noteEl.classList.toggle("is-box", !!kind);
    noteEl.classList.toggle("is-err", kind === "err");
  }

  // 고쳐 찾았다는 말·비슷한 이름만 있다는 말은 검색창 바로 아래(업체·용어 칸 위), 나머지 안내는 결과 자리에 둔다.
  function fixed(from, to) { return { fix: _t("‘{from}’ 결과가 없어 ‘{fixed}’(으)로 찾았습니다.", { from: from, fixed: to }) }; }
  function say(note) {
    var fix = note && note.fix;
    fixEl.hidden = !fix; fixEl.textContent = fix || "";
    noteEl.hidden = !note || !!fix;
    noteBox(""); noteEl.textContent = fix ? "" : note || "";
  }

  var params = new URLSearchParams(location.search);
  var Q = (params.get("q") || "").trim().slice(0, 120);
  var PERIODS = { "1y": 12, "3y": 36 };
  var state = { agency: params.get("agency") || "", source: params.get("src") || "",
    period: PERIODS[params.get("period")] ? params.get("period") : "",
    sort: params.get("sort") === "new" ? "new" : "" };
  var periodUnsupported = false;
  if (input) input.value = Q;

  var AGENCY_LABEL = {
    FDA: "FDA", MFDS: _t("식약처"), EMA: "EU", MHRA: _t("영국 MHRA"),
    HC: _t("캐나다"), PMDA: _t("일본 PMDA"), WHO: "WHO"
  };
  var SOURCE_LABEL = {
    "FDA 483": "FDA 483", "FDA Warning Letter": _t("FDA 경고서한"),
    "MFDS": _t("식약처"), "MFDS|gmp-inspection": _t("식약처 실사"),
    "MFDS|recall-quality": _t("식약처 회수"), "MFDS|admin-action": _t("식약처 행정처분"),
    "EU GMP NCR (EudraGMDP)": _t("EU GMP 부적합 보고서"),
    "MHRA GMP NCR": _t("영국 MHRA"), "Health Canada Inspection": _t("캐나다 실사")
  };
  var SORT_LABEL = { "new": _t("최신순") };
  var PERIOD_LABEL = { "1y": _t("최근 1년"), "3y": _t("최근 3년") };
  var label = function (map, v) { return Object.prototype.hasOwnProperty.call(map, v) ? map[v] : v; };

  // 식약처는 source 가 하나('MFDS')라 문서 종류까지 봐야 회수·행정처분·실사가 갈린다.
  function kindOf(source, type) {
    var k = source + "|" + (type || "");
    return Object.prototype.hasOwnProperty.call(SOURCE_LABEL, k) ? k : (source || "");
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function fmt(n) { return Number(n || 0).toLocaleString(_isEn ? "en-US" : "ko-KR"); }

  // ── 정규화·초성 ────────────────────────────────────────────────────────────
  var CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"; /* i18n-ignore */
  var compactMemo = new Map();   // 사전·업체 이름 수천 개를 순위와 낱말 표가 거듭 다듬는다 — 한 번만 한다
  function compact(s) {
    s = String(s || "");
    var v = compactMemo.get(s);
    if (v === undefined) compactMemo.set(s, v = s.toLowerCase().normalize("NFC").replace(/[\s\-_·.,()\[\]{}'"\/:;§]+/g, ""));
    return v;
  }
  function choseong(s) {
    var out = "";
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      if (c >= 0xac00 && c <= 0xd7a3) out += CHO.charAt(Math.floor((c - 0xac00) / 588));
      else if (/[ㄱ-ㅎ]/.test(s.charAt(i))) out += s.charAt(i);
    }
    return out;
  }
  var IS_CHO = /^[ㄱ-ㅎ\s]+$/;

  // ── [12-25 검색어 104개 점검] 이름 견주기 ──────────────────────────────────
  // 이름 하나가 여러 꼴로 불린다: 괄호 안 약어('… Action (CAPA)' → CAPA) · 가운뎃점 조각('모의시험·배지충전')
  // · 회사 꼴을 뺀 이름('(주)종근당' → 종근당, 'Pfizer, Inc.' → pfizer). 이 꼴과 완전히 같으면 표제어 다음으로 친다.
  var CORP = /(?:\(주\)|㈜|주식회사|\(유\)|유한회사)/g; /* i18n-ignore */
  var CORP_EN = /(?:[\s,]+(?:incorporated|inc|limited|ltd|llc|llp|corporation|corp|company|co|gmbh|ag|plc|pvt|private|s\.?a|s\.?p\.?a|b\.?v)\.?)+$/i;
  function bareFirm(s) { return String(s || "").replace(CORP, " ").trim().replace(CORP_EN, "").trim(); }
  var formsMemo = new Map();
  function nameForms(n) {
    var v = formsMemo.get(n);
    if (!v) formsMemo.set(n, v = nameParts(n));
    return v;
  }
  function nameParts(n) {
    var out = [], m = n.indexOf("(") < 0 ? null : /^(.*?)\s*\(([^()]+)\)\s*(.*)$/.exec(n);
    if (m) { out.push(m[1] + " " + m[3], m[1]); out = out.concat(m[2].split(/\s*,\s*/)); }
    n.split("·").forEach(function (x) { if (compact(x).length >= 3) out.push(x); });
    return out;
  }
  var formCache = {};
  function hasForm(n, qc) {
    var f = formCache[n];
    if (!f) f = formCache[n] = nameForms(n).map(compact).filter(function (x) { return x.length >= 2; });
    return f.indexOf(qc) >= 0;
  }
  // 짧은 영문(EMA·APR·OOS)이 다른 낱말 속(Freeman·Capricor)에 걸리지 않게 낱말 첫머리에서만 맞춘다.
  function insideWord(n, q) {
    if (!/^[a-z0-9+\-]{1,4}$/i.test(q)) {
      // 띄어쓰기를 뺀 이름에서 낱말 둘에 걸쳐 맞는 것('more than minimally' 속 Hanmi)도 뺀다.
      var l = q.toLowerCase().replace(/[^a-z0-9]/g, "");
      return /^[a-z0-9][a-z0-9 .+\-]*$/i.test(q) && compact(n).indexOf(compact(q)) > 0 && String(n).toLowerCase().indexOf(q.toLowerCase()) < 0
        && !new RegExp("(^|[^a-z0-9])" + l.split("").join("[^a-z0-9]*"), "i").test(n);
    }
    return !new RegExp("(^|[^a-z0-9])" + q.replace(/[^a-z0-9]/gi, "\\$&"), "i").test(n);
  }

  function scoreNames(names, q, qc, isCho) {
    var best = 0;
    for (var i = 0; i < names.length; i++) {
      var n = names[i];
      if (!n) continue;
      var sc = 0;
      if (isCho) {
        var nc = choseong(n);
        if (!nc) continue;
        if (nc === qc) sc = 90; else if (nc.indexOf(qc) === 0) sc = 70;
        else if (qc.length >= 2 && nc.indexOf(qc) > 0) sc = 50;
      } else {
        var cn = compact(n);
        if (!cn) continue;
        if (cn === qc) sc = 100;
        else if ((cn.indexOf(qc) >= 0 || n.indexOf("(") >= 0) && hasForm(n, qc)) sc = 95;
        else if (insideWord(n, q)) continue;
        else if (cn.indexOf(qc) === 0) sc = 80 - Math.min(10, cn.length - qc.length) / 2;
        else if (qc.length >= 2 && cn.indexOf(qc) > 0) sc = 60 - Math.min(10, cn.length - qc.length) / 2;
        else if (cn.length >= 2 && qc.indexOf(cn) >= 0 && cn.length >= qc.length * 0.6) sc = 55;
      }
      if (i === 0) sc += 2; // 표제어 우선(동의어보다)
      if (sc > best) best = sc;
    }
    return best;
  }

  // 조항 원문 문서 — 'Annex 1'·'부속서 1'·'ICH Q7'·'21 CFR Part 211', 그리고 문서 이름 뒤 번호('Annex 1 8.35')와
  // CFR 번호('211.204')는 그 조항으로. 부분 일치는 하지 않는다('Annex 1' 이 'Annex 11' 을 끌고 오지 않게).
  function docEntities(lk, q) {
    var out = [], docs = lk.docs || [];
    if (!docs.length) return out;
    function norm(s) {
      return String(s || "").toLowerCase().normalize("NFC").replace(/§/g, " ")
        .replace(/([a-z가-힣])(\d)/g, "$1 $2").replace(/(\d)([a-z가-힣])/g, "$1 $2").replace(/[\s\-_,:\[\]]+/g, " ").trim(); /* i18n-ignore */
    }
    function add(d, slug, no, score) {
      out.push({ kind: "doc", score: score, exact: true,
        item: { n: d.n + (slug ? (/^clauses\/cfr21\//.test(d.p) ? " § " : " ") + no : ""), t: slug ? "" : d.t, p: d.p + (slug ? slug + "/" : ""), m: slug ? "" : d.m, title: d.t } });
    }
    function has(d, slug) { return (" " + d.c + " ").indexOf(" " + slug + " ") >= 0; }
    var nq = norm(q), cfr = /^(?:21 cfr |cfr )?(?:part )?(\d{1,4})\.(\d+)(?:\s*\([a-z0-9]+\))*$/.exec(nq);
    docs.forEach(function (d) {
      if (cfr && d.p === "clauses/cfr21/" + cfr[1] + "/" && has(d, cfr[1] + "-" + cfr[2])) {
        add(d, cfr[1] + "-" + cfr[2], cfr[1] + "." + cfr[2], 56);   // 지적이 모인 조항 화면이 있으면(59점~) 그쪽이 먼저
        return;
      }
      var best = "";
      String(d.m || "").split(" | ").forEach(function (a) {
        var na = norm(a);
        if (na === nq) best = "=";
        else if (best !== "=" && nq.indexOf(na + " ") === 0) {
          var m = /^(?:§ ?|제 ?|section |clause )?(\d+(?:\.\d+)*)(?: ?(?:호|조|항))?$/.exec(nq.slice(na.length + 1)); /* i18n-ignore */
          if (m && has(d, m[1].replace(/\./g, "-"))) best = m[1];
        }
      });
      if (best === "=") add(d, "", "", 98);
      else if (best) add(d, best.replace(/\./g, "-"), best, 99);
    });
    return out;
  }

  // 한글로 부르는 해외 업체('화이자' → pfizer, data/firm_names_ko.json).
  // near: 끝 글자를 덜 쳐도('닥터레디') 가리키는 업체가 하나면 그 업체로 읽는다.
  function firmKo(lk, q, near) {
    var qc = compact(q), all = lk && lk.firm_ko || [];
    var pick = function (ok) { return all.filter(function (r) { return (r.k || []).some(function (k) { return ok(compact(k)); }); }); };
    var got = pick(function (k) { return k === qc; });
    if (!got.length && near && qc.length >= 3) {
      got = pick(function (k) { return k.indexOf(qc) === 0; });
      if (got.length > 1) return { k: [], q: [].concat.apply([], got.map(function (r) { return r.q; })) };   // '삼성바이오' → 두 회사 모두
    }
    return got[0] || null;
  }

  // ── [2026-12-28] 업체 이름으로 읽기 ────────────────────────────────────────
  // 이름표(assets/firm-names.json)는 공개 지적이 있는 업체 전부다. 여기서 하는 일은 '같은 이름의 다른 표기'를
  // 맞추는 것뿐이다: 회사 꼴((주)·Inc.) · 띄어쓰기 · 영문 글자와 한글 읽기(LG↔엘지) · 한글 이름의 로마자(Dong-A↔동아).
  // 이름이 비슷하기만 한 업체는 합치지 않는다 — 이름마다 따로 보이고 건수도 따로 센다.
  var LETTER = { a: "에이", b: "비", c: "씨", d: "디", e: "이", f: "에프", g: "지", h: "에이치", i: "아이", j: "제이", k: "케이", l: "엘", m: "엠", n: "엔", o: "오", p: "피", q: "큐", r: "알", s: "에스", t: "티", u: "유", v: "브이", w: "더블유", x: "엑스", y: "와이", z: "제트" }; /* i18n-ignore */
  // 영문으로 친 국내 업체 이름의 뒷말('LG Chem' → 엘지화학). 앞이 글자 이름(LG·SK·HK)일 때만 쓴다.
  var KO_TAIL = { world: ["월드"], chem: ["화학", "케미칼"], chemical: ["화학", "케미칼"], chemicals: ["화학", "케미칼"], pharma: ["제약", "팜", "파마"], pharmaceutical: ["제약"], pharmaceuticals: ["제약"], bio: ["바이오"], biotek: ["바이오텍"], bioscience: ["바이오사이언스"], biopharm: ["바이오팜"], biopharmaceuticals: ["바이오팜"], "life science": ["생명과학"], "life sciences": ["생명과학"], healthcare: ["헬스케어"] }; /* i18n-ignore */
  function spell(s) { return s.toLowerCase().replace(/[a-z]/g, function (c) { return LETTER[c]; }); }
  // 한글 이름의 열쇠: 회사 꼴·띄어쓰기를 빼고 영문 글자는 읽는 대로('동아ST' → 동아에스티). 네 글자까지만 글자 이름으로 본다.
  function koKey(s) {
    return compact(String(s || "").replace(/\s*(?:\(주\)|㈜|주식회사|\(유\)|\(유한\)|\(재\)|유한회사|^주\))\s*/g, " ") /* i18n-ignore */
      .replace(/[a-z]+/gi, function (w) { return w.length <= 4 ? spell(w) : w; })).replace(/&/g, "앤"); /* i18n-ignore */
  }
  function enWords(s) {
    return String(s || "").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/&#0?39;|['’`.]/g, "").replace(/&amp;/g, "&")
      .replace(/[^a-z0-9&가-힣]+/g, " ").replace(/^ ?the /, "").trim() /* i18n-ignore */
      .replace(/(?: (?:incorporated|inc|limited|ltd|llc|llp|lp|corporation|corp|company|co|gmbh|ag|plc|pvt|private|sa|spa|bv|sas|srl))+$/, "").trim();
  }
  // 로마자 표기는 회사마다 달라(Daewoong·Chongkundang·Boryung) 두 쪽을 같은 꼴로 줄여 견준다.
  var RR1 = ["g","gg","n","d","dd","r","m","b","bb","s","ss","","j","jj","ch","k","t","p","h"];
  var RR2 = ["a","ae","ya","yae","eo","e","yeo","ye","o","wa","wae","oe","yo","u","wo","we","wi","yu","eu","ui","i"];
  var RR3 = ["","g","gg","gs","n","nj","nh","d","l","lg","lm","lb","ls","lt","lp","lh","m","b","bs","s","ss","ng","j","ch","k","t","p","h"];
  function rrFold(s) {
    return s.replace(/[^a-z]/g, "").replace(/sh(?=[aeiou])/g, "s").replace(/wh/g, "hw").replace(/ahn/g, "an").replace(/ch/g, "j").replace(/k/g, "g").replace(/t/g, "d").replace(/p/g, "b").replace(/r/g, "l")
      .replace(/yeo|you/g, "yu").replace(/eo|oo|wo+/g, "u").replace(/eu/g, "u").replace(/([a-z])\1+/g, "$1").replace(/([bdgjs])\1/g, "$1");
  }
  function rr(ko, asis) {
    var out = "";
    for (var i = 0; i < ko.length; i++) {
      var c = ko.charCodeAt(i) - 0xac00;
      if (c < 0 || c > 11171) return "";
      out += RR1[Math.floor(c / 588)] + RR2[Math.floor(c % 588 / 28)] + RR3[c % 28];
    }
    return asis ? out : rrFold(out);
  }
  function firmIndex(fn) {
    return (fn && fn.firms || []).map(function (r) {
      var ko = _HANGUL.test(r[0]);
      return { n: r[0], keys: r[1], f: r[2], ko: ko ? koKey(r[0]) : "", en: ko ? "" : enWords(r[0]) };
    });
  }
  // 용어에 쓰인 낱말('바이오'·'quality')은 앞말이 같다는 것만으로 업체로 읽지 않는다.
  function plainWord(lk, fn, q) {
    var ko = _HANGUL.test(q), w = ko ? compact(q) : enWords(q);
    var common = fn && fn.common || [];
    if (!ko && /\s/.test(w)) return w.split(" ").every(function (x) { return common.indexOf(x) >= 0; });
    if (common.indexOf(w) >= 0) return true;
    return (lk && lk.terms || []).some(function (t) {
      return (" | " + t.n + " | " + (t.m || "") + " | " + (t.x || "") + " ").toLowerCase().split(/[\s|()·\/,\-]+/).indexOf(w) >= 0;
    });
  }
  /* 돌려주는 값: { list: [{n, keys, f, rank}], one } — rank 0 이름이 같다 · 1 앞말이 같다 · 2 이름 속 낱말.
     one 은 그 이름을 그대로 친 업체(국문·영문 이름이 확인된 한 업체는 함께). 업체로 읽히지 않으면 null. */
  function readFirms(idx, lk, fn, q) {
    var ko = _HANGUL.test(q), hits = [], raw = String(q || "").trim();
    if (compact(raw).length < 2 || IS_CHO.test(raw)) return null;
    function add(f, rank) {
      var o = hits.filter(function (h) { return h.f === f; })[0];
      if (o) o.rank = Math.min(o.rank, rank); else hits.push({ f: f, rank: rank });
    }
    function byKo(k, inner) {
      if (k.length < 2) return;
      idx.forEach(function (f) {
        if (!f.ko) return;
        if (f.ko === k) add(f, 0);
        else if (f.ko.indexOf(k) === 0) add(f, 1);
        else if (inner && k.length >= 3 && f.ko.indexOf(k) > 0) add(f, 2);
      });
    }
    function byEn(w, inner) {
      if (w.length < 2) return;
      var one = w.replace(/ /g, "");
      idx.forEach(function (f) {
        if (!f.en) return;
        if (f.en === w || (one.length >= 5 && f.en.replace(/ /g, "") === one)) add(f, 0);
        else if ((f.en + " ").indexOf(w + " ") === 0 || (w.length >= 6 && / /.test(w) && f.en.indexOf(w) === 0)
          || (one.length >= 7 && one === w && f.en.replace(/ /g, "").indexOf(one) === 0)) add(f, 1);   // 'SunPharma'
        else if (inner && w.length >= 4 && (" " + f.en + " ").indexOf(" " + w + " ") > 0) add(f, 2);
      });
    }
    function byPair() {   // 국문·영문 이름이 확인된 업체는 어느 쪽 이름으로 쳐도 두 이름을 함께 보인다.
      (fn && fn.pairs || []).forEach(function (p) {
        var own = hits.some(function (h) { return h.rank === 0 && h.f.keys.some(function (k) { return p.k.indexOf(k) >= 0; }); });
        var a = ko ? koKey(p.ko) : enWords(p.en), b = ko ? koKey(raw) : enWords(raw);
        var same = own || a === b, head = !same && (ko ? a.indexOf(b) === 0 : (a + " ").indexOf(b + " ") === 0);
        if (!same && !head) return;
        idx.forEach(function (f) {
          if (f.keys.some(function (k) { return p.k.indexOf(k) >= 0; })) add(f, same && (p.s || (ko ? f.ko : f.en) === b) ? 0 : 1);
        });
      });
    }
    var fk = firmKo({ firm_ko: fn && fn.ko || lk && lk.firm_ko }, raw, true);
    if (ko) {
      byKo(koKey(raw), true);
      if (!hits.length) {   // 'GC녹십자' → 녹십자: 앞에 붙인 글자 이름을 떼고 한 번 더
        var bare = raw.replace(/^[a-z]{2,4}\s*/i, "");
        if (bare !== raw && bare.length >= 2) byKo(koKey(bare), false);
      }
      if (fk) fk.q.forEach(function (x) { byEn(enWords(x), true); });
    } else {
      var w = enWords(raw), m = /^([a-z]{2,4})(?: ?([a-z ]*))$/.exec(w);
      byEn(w, true);
      // 글자 이름 + 뒷말: 'LG Chem' → 엘지화학, 'HK inno.N' 처럼 뒷말을 모르면 건드리지 않는다.
      if (m && /^[a-z]{2,4}\b/.test(w)) {
        if (!m[2] && w.length <= 3 && /^[A-Z&]+$/.test(raw)) byKo(koKey(raw), false);
        (KO_TAIL[m[2]] || []).forEach(function (t) { byKo(spell(m[1]) + t, false); });
      }
      if (!hits.length || !hits.some(function (h) { return h.f.ko; })) {
        // 한글 이름의 로마자: 'Hanmi' · 'Dong-A ST' · 'Daewoong Pharmaceutical'
        var tail = "", head = w, tm = / (pharmaceuticals?|pharma|pharm|bio|st)$/.exec(w);
        if (tm) { head = w.slice(0, tm.index); tail = tm[1]; }
        var h = rrFold(head), short = h.length === 4 && head.length >= 4;
        if (h.length >= 5 || short) idx.forEach(function (f) {
          if (!f.ko || !/^[가-힣]+$/.test(f.ko)) return; /* i18n-ignore */
          for (var i = 2; i <= Math.min(5, f.ko.length); i++) {
            if (rr(f.ko.slice(0, i), short) !== (short ? head.replace(/ /g, "") : h)) continue;
            var rest = f.ko.slice(i);
            if (short && !/^(?:제약|약품)$/.test(rest)) return; /* i18n-ignore */
            if (!tail) add(f, rest ? 1 : 0);
            else if (tail === "st" ? rest === "에스티" : tail === "bio" ? /^바이오/.test(rest) : /^(?:제약|약품|팜|파마|신약)/.test(rest)) add(f, 0); /* i18n-ignore */
            return;
          }
        });
      }
    }
    byPair();
    if (!hits.length) return null;
    var exact = hits.some(function (h) { return h.rank === 0; });
    // 'sterile products' 처럼 보통 말로만 된 두 낱말은 그 말로 시작하는 이름이 있을 때만, 마흔 곳이 넘으면 업체로 읽지 않는다.
    if (!fk && hits.length > 40) return null;
    if (!ko && /\s/.test(enWords(raw)) && !hits.some(function (h) { return h.rank < 2; }) && plainWord(lk, fn, raw)) return null;
    if (!exact && !fk) {
      if (!/\s/.test(raw) && plainWord(lk, fn, raw)) return null;
    }
    // '바이오' 처럼 여러 이름 가운데에 두루 쓰이는 말은 업체 이름이 아니다.
    if (ko && !exact && !fk && idx.filter(function (f) { return f.ko.indexOf(koKey(raw)) > 0; }).length >= 10) return null;
    // 한글 두세 글자는 다른 이름 속에도 흔하다 — 앞말이 맞는 업체가 있으면 이름 가운데만 맞는 업체는 뺀다.
    if (ko && !fk && hits.some(function (h) { return h.rank < 2; })) hits = hits.filter(function (h) { return h.rank < 2; });
    hits.sort(function (a, b) { return a.rank - b.rank || (ko ? (a.f.ko ? 0 : 1) - (b.f.ko ? 0 : 1) : 0) || b.f.f - a.f.f || (a.f.n < b.f.n ? -1 : 1); });
    return { list: hits.map(function (x) { return { n: x.f.n, keys: x.f.keys, f: x.f.f, rank: x.rank }; }), one: exact };
  }
  // 옛 이름·영문 이름·줄임말(data/firm_aliases.json — 하나씩 공개 자료로 확인한 것만). '한국화이자' 는 '화이자' 로 읽는다.
  function aliasOf(fn, q) {
    var ko = _HANGUL.test(q), k = ko ? koKey(q) : enWords(q).replace(/ /g, "");
    var a = (fn && fn.alias || []).filter(function (r) {
      return r.k.some(function (n) { return _HANGUL.test(n) === ko && (ko ? koKey(n) : enWords(n).replace(/ /g, "")) === k; });
    })[0];
    if (a) return a;
    var m = /^한국\s*(.{2,})$/.exec(String(q || "").trim()); /* i18n-ignore */
    return m && firmKo({ firm_ko: fn && fn.ko }, m[1]) ? { q: [m[1]], all: 1 } : null;
  }
  function readNames(idx, lk, fn, q) {
    var a = aliasOf(fn, q), own = readFirms(idx, lk, fn, q);
    if (!a) return own;
    var out = { list: [], one: false, q: a.q }, seen = {};
    a.q.forEach(function (n) {
      var r = readFirms(idx, lk, fn, n);
      if (!r) return;
      r.list.forEach(function (f) {
        if (seen[f.n] || (r.one && f.rank && !a.all && a.q.length < 2)) return;   // 그 이름 그대로인 업체가 있으면 그 업체만
        seen[f.n] = 1;
        if (a.o) f.was = q;
        out.list.push(f);
      });
      out.one = out.one || r.one;
    });
    if (own && !a.x) own.list.forEach(function (f) { if (!seen[f.n]) { f.rank = Math.max(1, f.rank); out.list.push(f); } });
    return out;
  }

  // ── 0건일 때 한 번 더 ─────────────────────────────────────────────────────
  // 답도 문장도 없을 때만: ① 영문 오타(지적 검색 findings.js fixTypos 와 같은 규칙) ② 한글 오타(자모 하나 차이)
  // ③ 여러 낱말이면 사전에 있는 가장 긴 부분. 무엇으로 바꿨는지는 화면에 적는다.
  function dist(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    var d = [], i, j;
    for (i = 0; i <= a.length; i++) d[i] = [i];
    for (j = 1; j <= b.length; j++) d[0][j] = j;
    for (i = 1; i <= a.length; i++) {
      for (j = 1; j <= b.length; j++) {
        d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
      }
    }
    return d[a.length][b.length];
  }
  // [12-25] 멀쩡한 낱말은 고치지 않는다 — 문장 50개 점검에서 9문장이 released→release·paint→point·There→thera 로 바뀌었다.
  // 아는 낱말 = 사전 낱말 · 그 낱말의 꼴바꿈(operators·documented·rewritten) · 흔한 영어 낱말.
  var COMMON = " about above after again against almost already although always among another around because been before began being below between beyond both cannot could doing during either enough every found further given having however later least might missing never often other others ought paint place rather right seven several shall should since still their theirs them then there these thing things think third those three through together toward towards under until using water wants where whether which while whole whose within without would write wrong years ";
  function knownWord(voc, w) {
    if (voc[w] || COMMON.indexOf(" " + w + " ") >= 0) return true;
    var has = function (x) { return x.length >= 4 && !!(voc[x] || (voc[x + "s"] && !/s$/.test(x))); };
    var stems = function (x) {
      var out = [x], m = /^(.+?)(ies|ied)$/.exec(x);
      if (m) out.push(m[1] + "y");
      m = /^(.+?)(ing|ed|es|ers|er|ors|or|ly|s)$/.exec(x);
      if (m) {
        out.push(m[1], m[1] + "e");
        if (/(.)\1$/.test(m[1])) out.push(m[1].slice(0, -1));   // stopped → stop
      }
      return out;
    };
    var bare = w.replace(/^(?:re|un|non|pre|dis|mis)(?=[a-z]{4})/, "");
    return stems(w).concat(bare !== w ? stems(bare) : []).some(has);
  }
  function fixLatin(lk, q) {
    var voc = {}, changed = 0, unknown = 0;
    var add = function (s) {
      String(s || "").toLowerCase().split(/[^a-z]+/).forEach(function (w) { if (w.length >= 5) voc[w] = (voc[w] || 0) + 1; });
    };
    (lk.terms || []).forEach(function (t) { add(t.n); add(t.m); });
    (lk.firms || []).forEach(function (f) { add(f.n); });
    (lk.names || []).forEach(add);   // 업체 이름표의 이름 — 업체 이름을 용어로 고치지 않는다
    var out = q.split(/(\s+)/).map(function (w) {
      var lw = w.toLowerCase();
      if (!/^[a-z]{5,}$/.test(lw) || knownWord(voc, lw)) return w;
      unknown++;
      var max = lw.length >= 8 ? 2 : 1, best = "", bd = max + 1, bf = 0;
      Object.keys(voc).forEach(function (c) {
        var dd = dist(lw, c, max);
        if (dd < bd || (dd === bd && voc[c] > bf)) { bd = dd; best = c; bf = voc[c]; }
      });
      if (best && bd <= max) { changed++; return best; }
      return w;
    }).join("");
    // 다섯 낱말부터는 문장으로 본다 — 모르는 낱말이 딱 하나일 때만 그 낱말을 오타로 고친다.
    if (q.trim().split(/\s+/).length >= 5 && unknown > 1) return "";
    return changed ? out : "";
  }
  function jamo(s) { return s.normalize("NFD"); }
  function fixHangul(lk, q) {
    var qc = compact(q), best = "", many = false;
    if (qc.length < 4 || !/^[가-힣]+$/.test(qc)) return ""; /* i18n-ignore */
    var qj = jamo(qc);
    function look(n) {
      var c = compact(n);
      if (!c || Math.abs(c.length - qc.length) > 1 || dist(qj, jamo(c), 1) !== 1) return;
      if (best && compact(best) !== c) many = true;
      best = best || n;
    }
    (lk.terms || []).forEach(function (t) { [t.n].concat(String(t.m || "").split(" | ")).forEach(look); });
    (lk.firms || []).forEach(function (f) { look(bareFirm(f.n)); });
    (lk.firm_ko || []).forEach(function (r) { (r.k || []).forEach(look); });
    return many ? "" : best;   // 비슷한 이름이 둘 이상이면 고르지 않는다(다른 업체로 잘못 보내지 않게).
  }
  // 업체 이름 오타. 돌려주는 값: { names, sure } — sure 면 그 업체의 글까지 보이고, 아니면 이름만 후보로 보인다.
  // 한 글자만 달라도 다른 회사인 일이 많다(동구제약·동국제약, Patheon·Pantheon): 한글은 앞이름이 네 글자부터,
  // 영문은 이름표에 한글로도 적힌 업체와 한 글자 다를 때만 sure 다. 나머지는 후보로만 둔다.
  // one: 한글 후보가 하나뿐. 적합판정 목록까지 보고 친 이름의 업체가 정말 없을 때만 글까지 보인다(부르는 쪽).
  var KO_END = /(?:제약공업|약품공업|바이오제약|제약|약품|화학|케미칼|신약|파마|팜)$/; /* i18n-ignore */
  function nearFirms(idx, lk, fn, q) {
    var raw = String(q || "").trim(), got = {}, names;
    if (!fn || !raw || IS_CHO.test(raw)) return null;
    if (_HANGUL.test(raw)) {
      var k = koKey(raw), kj = jamo(k), sure = false;
      if (k.length < 2 || !/^[가-힣]+$/.test(k)) return null; /* i18n-ignore */
      var look = function (n, show) {
        var c = koKey(n);
        if (!/^[가-힣]+$/.test(c) || Math.abs(c.length - k.length) > 1 || got[c] || dist(kj, jamo(c), 1) !== 1) return; /* i18n-ignore */
        if (c.length !== k.length && k.length < 4) return;
        var core = c.replace(KO_END, "");
        got[c] = { n: show || n, sure: core.length >= 4 || (core.length >= 2 && core !== c && k.indexOf(core) === 0) };
      };
      idx.forEach(function (f) { if (f.ko) look(f.n, bareFirm(f.n)); });
      (fn.ko || []).forEach(function (r) { r.k.forEach(function (n) { look(n); }); });
      (fn.alias || []).forEach(function (r) { r.k.forEach(function (n) { if (_HANGUL.test(n)) look(n); }); });
      names = Object.keys(got);
      sure = names.length === 1 && got[names[0]].sure;
      return names.length && names.length <= 3 ? { names: names.map(function (c) { return got[c].n; }), sure: sure, one: names.length === 1 } : null;
    }
    var w = enWords(raw);
    if (!/^[a-z]{5,}$/.test(w)) return null;
    var max = w.length >= 8 ? 2 : 1, bd = max + 1, known = {}, brand = {}, term = false;
    (fn.ko || []).forEach(function (r) { r.q.forEach(function (x) { brand[enWords(x).split(" ")[0]] = 1; }); });
    (lk && lk.terms || []).forEach(function (t) {
      (t.n + " " + (t.m || "")).toLowerCase().split(/[^a-z]+/).forEach(function (x) { if (x.length >= 5) known[x] = 1; });
    });
    if (knownWord(known, w)) return null;
    idx.forEach(function (f) {
      var h = f.en.split(" ")[0];
      if (h.length < 5 || got[h] || (fn.common || []).indexOf(h) >= 0) return;
      var d = dist(w, h, max);
      if (d <= max) { got[h] = d; bd = Math.min(bd, d); }
    });
    if (Object.keys(known).some(function (x) { return dist(w, x, max) <= Math.min(max, bd); })) return null;   // 용어의 오타일 수 있다
    names = Object.keys(got).filter(function (h) { return got[h] === bd; });
    // 널리 알려진 이름(이름표에 한글로도 적힌 업체)과 가장 가까우면 그쪽
    var top = names.filter(function (h) { return brand[h]; });
    if (top.length === 1) names = top;
    return names.length && names.length <= 3 ? { names: names, sure: top.length === 1 && bd === 1 } : null;
  }
  // 이 말만 남겨서는 찾지 않는다: 'Kolmar Korea' 가 'Korea' 로 좁아져 엉뚱한 글 수백 건이 나왔다.
  var TOO_WIDE = /^(?:korea|japan|china|india|usa?|uk|germany|inc|ltd|co|corp|corporation|company|pharma?|pharmaceuticals?|한국|일본|중국|인도|미국|제약|주식회사)\.?,?$/i; /* i18n-ignore */
  function narrow(lk, q) {
    var w = q.split(/\s+/);
    for (var len = w.length - 1; len >= 1; len--) {
      var got = null;
      for (var i = 0; i + len <= w.length; i++) {
        var sub = w.slice(i, i + len).join(" ");
        if (compact(sub).length < 2 || TOO_WIDE.test(sub)) continue;
        rankEntities({ terms: lk.terms }, sub).forEach(function (e) {
          if (e.exact && (e.item.c || 0) < 1000 && (!got || (e.item.c || 0) > (got.e.item.c || 0))) got = { q: sub, e: e };
        });
      }
      if (got) return got;
    }
    return null;
  }

  var FN = null, firmIdx = [];   // 업체 이름표(assets/firm-names.json). 없으면 종전처럼 lookup 의 업체만 본다.

  function rankEntities(lk, q) {
    var isCho = IS_CHO.test(q);
    var qc = isCho ? q.replace(/\s+/g, "") : compact(q);
    if (!qc) return [];
    var out = [];
    function push(kind, item, names, weight) {
      var s = scoreNames(names, q, qc, isCho);
      if (s >= (isCho ? 50 : 55)) out.push({ kind: kind, item: item, score: s + weight, exact: s >= 95, named: s >= 100 });
    }
    if (!isCho) (lk.agencies || []).forEach(function (a) {
      if (String(a.m || "").split(" | ").some(function (n) { return compact(n) === qc; })) {
        out.push({ kind: "agency", item: a, score: 110, exact: true });
      }
    });
    (lk.terms || []).forEach(function (t) {
      push("term", t, [t.n].concat(String(t.m || "").split(" | "), t.x ? t.x.split(" | ") : []), Math.min(3, (t.c || 0) / 200));
    });
    (lk.firms || []).forEach(function (f) {
      push("firm", f, [f.n].concat(String(f.m || "").split(" | "), bareFirm(f.n)), Math.min(3, (f.f || 0) / 30));
    });
    var digits = /\d/.test(q);
    (lk.clauses || []).forEach(function (c) {
      push("clause", c, [c.n].concat(String(c.m || "").split(" | ")), digits ? 4 : 0);
    });
    if (!isCho) out = out.concat(docEntities(lk, q));
    out.sort(function (a, b) { return b.score - a.score; });
    return out;
  }

  function entityHref(e) {
    if (e.kind === "agency" || e.kind === "doc") return ROOT + e.item.p;
    if (e.kind === "term") return ROOT + "glossary/" + encodeURIComponent(e.item.id) + "/";
    if (e.kind === "firm" && e.item.key) return ROOT + "findings/firm/index.html?key=" + encodeURIComponent(e.item.key);
    if (e.kind === "firm") return ROOT + "findings/firm/" + encodeURIComponent(e.item.slug) + "/";
    return ROOT + "findings/clause/" + encodeURIComponent(e.item.slug) + "/";
  }
  var KIND_LABEL = { term: _t("용어"), firm: _t("업체"), clause: _t("조항"),
    doc: _t("조항 원문"), agency: _t("기관") };

  function renderBest(e) {
    bestEl.textContent = "";
    if (!e) { bestEl.hidden = true; return; }
    var it = e.item;
    bestEl.appendChild(el("span", "sr-kind", KIND_LABEL[e.kind]));
    var a = el("a", "sr-best-t", it.n);
    a.href = entityHref(e);
    if (e.kind === "term" && it.s) a.appendChild(el("span", "", it.s));
    if ((e.kind === "clause" || e.kind === "doc") && it.t) a.appendChild(el("span", "", it.t));
    bestEl.appendChild(a);
    if (e.kind === "term") {
      if (it.e) bestEl.appendChild(el("p", "", it.e));
      var bits = [];
      if (it.g && it.g.length) bits.push(_t("근거 조항") + " " + it.g.join(", "));
      if (bits.length) bestEl.appendChild(el("span", "sr-meta", bits.join(" · ")));
    } else if (e.kind === "firm" && it.certs) {
      bestEl.appendChild(el("span", "sr-meta", _t("적합판정 {n}곳", { n: fmt(it.certs) })));
    } else if (e.kind === "firm") {
      var ag = (it.a || []).map(function (x) { return label(AGENCY_LABEL, x); }).join(", ");
      bestEl.appendChild(el("span", "sr-meta",
        _t("공개 문서 {n}건", { n: fmt(it.d) }) + " · " + _t("지적 {n}건", { n: fmt(it.f) }) +
        (ag ? " · " + ag : "") + (it.l ? " · " + _t("최근 공개 {date}", { date: it.l }) : "")));
    } else if (e.kind === "clause") {
      bestEl.appendChild(el("span", "sr-meta",
        _t("공개 문서 {n}건", { n: fmt(it.d) }) + " · " + _t("지적 {n}건", { n: fmt(it.f) })));
    }
    bestEl.hidden = false;
  }

  // 적합판정 업체(certs)는 늦게 붙는다 — 먼저 나온 10개는 그대로 두고 그 뒤에 따로 10개까지.
  function renderPills(list, certs) {
    pillsEl.textContent = "";
    var seen = {}, shown = 0;
    list.concat(certs || []).forEach(function (e, i) {
      if (i === list.length) shown = 0;
      var href = entityHref(e);
      if (seen[href]) return;
      seen[href] = 1;
      if (++shown > 10) return;
      var a = el("a", "", e.item.n);
      a.href = href;
      a.appendChild(el("small", "", KIND_LABEL[e.kind]));
      pillsEl.appendChild(a);
    });
    moreEl.hidden = !pillsEl.childNodes.length;
  }

  // 기간: 최근 n개월 = 이번 달 포함 n개월 → 서버에는 월 범위 "YYYY-MM.."(153)로 보낸다.
  function periodRange(code) {
    var n = PERIODS[code] || 0;
    if (!n) return "";
    var d = new Date(), y = d.getFullYear(), m = d.getMonth() + 1 - (n - 1);
    while (m <= 0) { m += 12; y -= 1; }
    return y + "-" + (m < 10 ? "0" : "") + m + "..";
  }

  // ── [2026-12-28] 업체 답: 이름에 걸리는 업체를 나란히 ─────────────────────
  // 그 이름을 그대로 친 업체만 크게, 나머지는 이름·건수로 나란히 둔다. 여기 적힌 건수의 합이 아래 목록의 건수다.
  var FIRM_ROWS = 6;
  function firmHref(f, lk) {
    var hit = (lk && lk.firms || []).filter(function (x) { return f.keys.some(function (k) { return hasFirmKey(x, k); }); })[0];
    return hit ? ROOT + "findings/firm/" + encodeURIComponent(hit.slug) + "/"
      : ROOT + "findings/firm/index.html?key=" + encodeURIComponent(f.keys[0]);
  }
  function plainName(n) { return String(n || "").replace(/&#0?39;/g, "'").replace(/&amp;/g, "&"); }
  function firmMeta(f) {
    var bits = [];
    if (f.f) bits.push(_t("지적 {n}건", { n: fmt(f.f) }));
    if (f.certs) bits.push(_t("적합판정 {n}건", { n: fmt(f.certs) }));
    (f.a || []).forEach(function (x) { bits.push(label(AGENCY_LABEL, x)); });
    if (f.l) bits.push(_t("최근 공개 {date}", { date: f.l }));
    if (f.was) bits.push(_t("옛 이름 {name}", { name: f.was }));
    var m = el("span", "sr-meta");
    bits.forEach(function (b, i) { m.appendChild(el("span", "sr-nb", (i ? "· " : "") + b)); if (i < bits.length - 1) m.appendChild(document.createTextNode(" ")); });
    return m;
  }
  function renderFirms(r, lk, open) {
    bestEl.textContent = "";
    bestEl.appendChild(el("span", "sr-kind", r.near ? _t("비슷한 이름의 업체") : KIND_LABEL.firm));
    var box = null;
    r.list.forEach(function (f, i) {
      var big = f.rank === 0 && r.one && !r.near;
      if (!open && i >= FIRM_ROWS && r.list.length > FIRM_ROWS + 1) return;
      var row = el("div", big ? "sr-firm sr-firm-1" : "sr-firm");
      var a = el("a", big ? "sr-best-t" : "sr-firm-n", plainName(f.n));
      a.href = firmHref(f, lk);
      row.appendChild(a);
      row.appendChild(firmMeta(f));
      if (big) bestEl.appendChild(row);
      else {
        if (!box) { box = el("div", "sr-firms"); bestEl.appendChild(box); }
        box.appendChild(row);
      }
    });
    if (!open && r.list.length > FIRM_ROWS + 1) {
      var b = el("button", "sr-firm-more", _t("업체 {n}곳 모두 보기", { n: fmt(r.list.length) }));
      b.type = "button";
      b.addEventListener("click", function () { r.open = true; renderFirms(r, lk, true); });
      bestEl.appendChild(b);
    }
    bestEl.hidden = false;
  }

  function rest(query) {
    return _fetchT(URL_ + "/rest/v1/" + query, { timeoutMs: 9000,
      headers: { apikey: KEY, Authorization: "Bearer " + KEY } }).then(function (r) {
      if (!r.ok) throw new Error("rest " + r.status);
      return r.json();
    }).then(function (d) { if (!Array.isArray(d)) throw new Error("shape"); return d; });
  }
  function inList(v) {
    return "in.(" + v.map(function (k) { return '"' + String(k).replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"'; }).join(",") + ")";
  }
  function fillText(rows, texts, early) {
    var by = {};
    texts.forEach(function (t) { by[t.finding_id] = t; });
    rows.forEach(function (x) {
      var t = by[x.finding_id];
      if (t) { x.finding_text = t.finding_text || ""; x.finding_text_ko = t.finding_text_ko || ""; x.evidence_url = t.evidence_url; x.document_id = t.document_id; x.early = !!early; }
    });
  }
  // 가벼운 줄(글 없이)로 건수·필터를 화면에서 만들고, 보이는 만큼만 본문을 읽는다.
  // o.window: 관련순에서 한 번에 읽어 순서를 매길 줄 수 · o.groups: 칠할 낱말 · o.sort: 정렬 고르기를 보인다.
  function rowList(all, o) {
    var seq = o.seq, shown = 10;
    function kind(x) { return kindOf(x.source, x.document_type); }
    function keep(x, skip) {
      var from = periodRange(state.period).slice(0, 7);
      return (skip === "agency" || !state.agency || x.agency === state.agency)
        && (skip === "source" || !state.source || kind(x) === state.source || x.source === state.source)
        && (skip === "period" || !from || String(x.published_date || "") >= from);
    }
    function facet(skip, val) {
      var c = {};
      all.forEach(function (x) { if (keep(x, skip)) { var v = val(x); if (v) c[v] = (c[v] || 0) + 1; } });
      return Object.keys(c).map(function (v) { return { v: v, c: c[v] }; })
        .sort(function (a, b) { return b.c - a.c || (a.v < b.v ? -1 : 1); });
    }
    function readText(list) {
      var need = list.filter(function (x) { return !("finding_text" in x); });
      if (!need.length) return Promise.resolve();
      return rest("findings?select=finding_id,finding_text,finding_text_ko,evidence_url,document_id&finding_id="
        + encodeURIComponent(inList(need.map(function (x) { return x.finding_id; })))).then(function (res) {
        fillText(need, res);
        need.forEach(function (x) { if (!("finding_text" in x)) x.finding_text = ""; });
      });
    }
    // 먼저 고른 글(early)이 한 화면을 채우면 그 안에서만 견준다 — 나머지 글을 더 읽느라 기다리지 않는다.
    function firstWindow(rows) {
      var n = rows.filter(function (x) { return x.early; }).length;
      return n >= READY ? n : o.window;
    }
    // 관련순 = 친 말이 그대로 있는 글, 친 낱말이 한자리에 모인 글, 온전하고 짧은 글 먼저. 같으면 최신순.
    function ranked(rows) {
      if (!o.groups || state.sort) return rows;
      var out = [], seen = {}, w = firstWindow(rows);
      for (var i = 0; i < Math.min(rows.length, shown); i += w, w = o.window) {
        out = out.concat(rows.slice(i, i + w).map(function (x, k) {
          var t = pickText(x, o.groups), body = _bodyText(x), near = t.text.slice(0, SPAN + 60);
          var soft = (o.soft || []).filter(function (g) { return findMarks(near, [g]).length; }).length;
          // 낱말끼리 가까울수록, 한 낱말이면 글 앞쪽에 나올수록 먼저.
          var far = o.groups.length === 1 ? Math.min(3, Math.floor(t.at / 70)) : t.n < 2 ? 0 : t.gap <= 12 ? 0 : t.gap <= 40 ? 3 : t.gap <= 90 ? 5 : 7;
          return { x: x, i: k, s: rough(body) * 2 + (listy(near) ? 7 : 0) + (ASK.test(near) ? 5 : 0) - t.n * 8 - soft * 3 + far - (o.typed && findMarks(body, [o.typed]).length ? (o.groups.length > 1 ? 6 : 2) : 0), t: near };
        }).sort(function (a, b) { return a.s - b.s || a.i - b.i; }).map(function (y) {   // 같은 글이 여러 문서에 있으면 하나만 앞에
          if (seen[y.t]) y.s += 20;
          seen[y.t] = 1;
          return y;
        }).sort(function (a, b) { return a.s - b.s || a.i - b.i; }).map(function (y) { return y.x; }));
      }
      return out;
    }
    function card(x) {
      var li = el("li", "sr-hit"), text = _bodyText(x);
      // 영어 화면에는 한국어 문장을 싣지 않는다 — 문서 종류·업체·날짜와 원문 링크만 둔다.
      if (text && !(_isEn && _HANGUL.test(text))) {
        var p = el("p", "", o.groups ? "" : text);
        if (o.groups) drawMarked(p, pickText(x, o.groups), o.groups);
        li.appendChild(p);
      }
      var meta = el("span", "sr-meta");
      meta.appendChild(document.createTextNode([label(SOURCE_LABEL, kind(x)), plainName(o.name(x) || ""), x.published_date || ""].filter(Boolean).join(" · ")));
      var href = _docPageHref(ROOT, x.document_id);
      if (href || x.evidence_url) {
        var a = el("a", "", href ? _t("문서 보기") : _t("원문"));
        a.href = href || x.evidence_url;
        if (!href) { a.rel = "noopener"; a.target = "_blank"; }
        meta.appendChild(document.createTextNode(" · ")); meta.appendChild(a);
      }
      li.appendChild(meta);
      return li;
    }
    // 먼저 온 글만으로 첫 열 건을 그린다. 고르는 기준이 다 받은 뒤와 같아 순서는 바뀌지 않는다. 건수·필터 자리는 비워 둔다.
    function preview() {
      renderFilters({ facets: { by_agency: facet("agency", function (x) { return x.agency; }), by_source: facet("source", kind), by_month: [] }, sort: o.sort }, function () {});
      if (barEl) barEl.style.visibility = "hidden";
      hitsH.textContent = _t("지적 문장");
      noteEl.hidden = true;
      hitsEl.textContent = "";
      ranked(all).slice(0, shown).forEach(function (x) { hitsEl.appendChild(card(x)); });
    }
    function draw() {
      var mine = runSeq = ++seq;
      if (barEl) barEl.style.visibility = "";
      var rows = all.filter(function (x) { return keep(x, ""); });
      renderFilters({ facets: { by_agency: facet("agency", function (x) { return x.agency; }),
        by_source: facet("source", kind),
        by_month: facet("period", function (x) { return String(x.published_date || "").slice(0, 7); }) }, sort: o.sort },
        function () { shown = 10; redraw(); });
      hitsH.textContent = _t("지적 문장 {n}건", { n: fmt(rows.length) });
      if (!rows.length) {
        setBusy(false); hitsEl.textContent = "";
        noteEl.hidden = !all.length;
        noteBox("zero"); noteEl.textContent = _t("고른 조건에 맞는 글이 없습니다.");
        return Promise.resolve();
      }
      // 관련순은 먼저 고른 글부터 견준다(나머지는 최신순 그대로).
      if (o.groups && !state.sort) rows = [true, false].reduce(function (r, k) { return r.concat(rows.filter(function (x) { return !!x.early === k; })); }, []);
      var want = shown;
      if (o.groups && !state.sort) for (want = firstWindow(rows); want < shown;) want += o.window;
      return Promise.all([readText(rows.slice(0, want)), _fetchDocPages(ASSET_ROOT)]).then(function () {
        if (mine !== runSeq) return;
        setBusy(false);
        say(o.note);
        hitsEl.textContent = "";
        ranked(rows).slice(0, shown).forEach(function (x) { hitsEl.appendChild(card(x)); });
        if (rows.length > shown) {
          var li = el("li", "sr-hit-more"), b = el("button", "sr-retry", _t("더 보기"));
          b.type = "button";
          b.addEventListener("click", function () { shown += 10; b.disabled = true; draw().catch(function () { b.disabled = false; }); });
          li.appendChild(b); hitsEl.appendChild(li);
        }
      });
    }
    function redraw() {
      draw().catch(function () { setBusy(false); hitsEl.textContent = ""; failNote(redraw); });
    }
    return o.preview ? preview() : draw();
  }

  // 업체의 지적은 업체 키로만 읽는다 — 문장 속 우연한 글자 일치가 섞이지 않는다. 먼저 목록(가벼운 칸)을 한 번에
  // 받아 건수·필터를 만들고, 보이는 열 건만 본문을 읽는다.
  function runFirms(r, lk) {
    var seq = ++runSeq, owner = {};
    r.list.forEach(function (f) { f.keys.forEach(function (k) { owner[k] = f; }); });
    hitsEl.textContent = "";
    say(r.note);   // 업체 칸은 이미 고친 이름으로 떠 있다 — 글을 기다리지 않고 먼저 알린다
    noteEl.hidden = false; noteBox(""); noteEl.textContent = _t("지적 문장 검색 중");
    setBusy(true);
    var top = r.list[0], name = bareFirm(plainName(top.n));
    var typed = r.list.some(function (f) { return f.n.toLowerCase().indexOf(Q.toLowerCase()) >= 0; }) ? Q : name;
    allA.href = r.list.length === 1 ? firmHref(top, lk) : explorerHref(typed, false);
    advA.href = explorerHref(typed, false);
    var keys = Object.keys(owner);
    return (keys.length ? rest("findings?select=finding_id,source,document_type,agency,published_date,firm_key&firm_key="
      + encodeURIComponent(inList(keys)) + "&order=published_date.desc.nullslast,finding_id&limit=1000") : Promise.resolve([])).then(function (rows) {
      if (seq !== runSeq) return;
      r.list.forEach(function (f) { f.f = 0; f.l = ""; f.a = []; });
      rows.forEach(function (x) {
        var f = owner[x.firm_key];
        if (!f) return;
        f.f++;
        if (String(x.published_date || "") > f.l) f.l = String(x.published_date);
        if (x.agency && f.a.indexOf(x.agency) < 0) f.a.push(x.agency);
      });
      // 그 이름을 그대로 친 업체의 글이 먼저, 그 안에서는 최신순(서버 정렬).
      var all = [0, 1].reduce(function (o, k) { return o.concat(rows.filter(function (x) { return owner[x.firm_key] && (r.one && owner[x.firm_key].rank === 0 ? 0 : 1) === k; })); }, []);
      renderFirms(r, lk, r.open);
      logTerm(all.length);
      return rowList(all, { seq: seq, note: r.note, name: function (x) { return (owner[x.firm_key] || {}).n || x.firm_name; } });
    }).catch(function () {   // 못 받은 것을 '없다' 로 적지 않는다 — 문장 검색으로 돌아가지 않고 다시 시도를 둔다.
      if (seq !== runSeq) return;
      setBusy(false);
      hitsEl.textContent = "";
      failNote(function () { runFirms(r, lk); });
    });
  }
  // 국내 업체는 유효한 적합판정 수를 함께 적는다(203). 늦거나 실패하면 그 칸만 없다.
  function addCerts(r, lk) {
    r.list.filter(function (f) { return _HANGUL.test(f.n) && !f.certs; }).slice(0, 3).forEach(function (f) {
      _fetchT(URL_ + "/rest/v1/rpc/firm_mfds_timeline", { timeoutMs: 6000, method: "POST",
        headers: { apikey: KEY, Authorization: "Bearer " + KEY, "Content-Type": "application/json" },
        body: JSON.stringify({ p_firm_key: f.keys[0] }) }).then(function (x) { return x.ok ? x.json() : null; }).then(function (d) {
        var n = d && Array.isArray(d.certs) ? d.certs.length : 0;
        if (n) { f.certs = n; renderFirms(r, lk, r.open); }
      }).catch(function () {});
    });
  }

  // ── [2026-12-24] 식약처 적합판정 업체 ─────────────────────────────────────
  // lookup.json 에는 공개 문서가 있는 업체의 대표 이름만 있다. 적합판정만 있는 업체와 한글 이름으로만
  // 찾히는 업체(휴젤 → hugel)는 mfds_cert_firm_search(209)로 찾는다. 화면을 열 때 한 번만 부르고,
  // 늦거나 실패해도 나머지 결과는 기다리지 않는다('0건' 안내만 이 답을 본 뒤에 낸다).
  var certHits = [], certDown = false;   // certDown: 묻지 못했다 — 빈 답과 다르다
  // 적합판정 목록의 이름은 한글이다: 'SK바이오사이언스'·'SK bioscience' → 에스케이바이오사이언스
  function certName(q) {
    if (_HANGUL.test(q)) return koKey(q);
    var m = /^([a-z]{2,4}) ([a-z ]+)$/.exec(enWords(q)), t = m && KO_TAIL[m[2]];
    return t ? spell(m[1]) + t[0] : q;
  }
  function fetchCertFirms(q) {
    if (!URL_ || !KEY || Q.length < 2 || IS_CHO.test(Q)) return Promise.resolve([]);
    return _fetchT(URL_ + "/rest/v1/rpc/mfds_cert_firm_search", {
      timeoutMs: 5000,
      method: "POST",
      headers: { apikey: KEY, Authorization: "Bearer " + KEY, "Content-Type": "application/json" },
      body: JSON.stringify({ p_q: certName(q || Q), p_limit: 20 })
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      certDown = !(d && Array.isArray(d.items));
      return certDown ? [] : d.items;
    }).catch(function () { certDown = true; return []; });
  }
  // lookup 의 업체에는 키 칸이 없고 찾는 말(m)의 마지막이 업체 키다("hugel, inc. | hugel").
  function hasFirmKey(f, key) {
    return (" | " + (f.m || "")).slice(-(key.length + 3)) === " | " + key.toLowerCase();
  }
  // 이미 찾은 업체는 빼고, 영어 화면은 영어 이름이 있으면 그 이름으로 적는다.
  function certEntities(items, lk, ranked) {
    return items.filter(function (it) {
      return it && it.firm_key && it.certs && !ranked.some(function (e) {
        return e.kind === "firm" && hasFirmKey(e.item, it.firm_key);
      });
    }).map(function (it) {
      var en = _isEn && ((lk && lk.firms) || []).filter(function (f) { return hasFirmKey(f, it.firm_key); })[0];
      return { kind: "firm", score: 0, item: { n: en ? en.n : it.firm_name, key: it.firm_key, certs: it.certs } };
    });
  }

  // ── 지적 문장 ──────────────────────────────────────────────────────────────
  var rpcDeadline = 0;
  function rpc(q, textOnly, attempt, alts) {
    // [11-15] 재시도 포함 15초 안에 결과 또는 실패 안내(시도당 최대 9초).
    if (!attempt) rpcDeadline = Date.now() + 15000;
    var body = {
      // 쪽당 24건 = 서버 캐시(findings_search_cache, 086)의 키와 같은 값 — 용어 사례 검색어는
      // 미리 계산된 답을 받는다(8건이면 키가 달라 매번 새로 계산, 3초 제한에 걸렸다). 화면은 10줄만 쓴다.
      p_q: q, p_text_only: !!textOnly, p_page: 1, p_docs_per_page: 24,
      p_agency: state.agency, p_source: state.source,
      p_orig_lang: _isEn ? "en" : ""
    };
    // 기간을 고르지 않으면 p_month 를 아예 안 보낸다 — 캐시 키(086)가 종전과 같다.
    var period = periodUnsupported ? "" : periodRange(state.period);
    if (period) body.p_month = period;
    if (alts) {   // 0건 뒤 한 번 더 — 같은 뜻의 표기를 함께 찾는 함수(175). 인자를 모두 보낸다.
      body.p_alts = alts;
      ["p_category", "p_month", "p_evidence", "p_review_status", "p_country"].forEach(function (k) { body[k] = body[k] || ""; });
      body.p_sort = "relevance";
    }
    return _fetchT(URL_ + "/rest/v1/rpc/" + (alts ? "findings_search_ranked" : "findings_search"), {
      timeoutMs: Math.max(2000, Math.min(9000, rpcDeadline - Date.now())),
      method: "POST",
      headers: { apikey: KEY, Authorization: "Bearer " + KEY, "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_search " + r.status);
      return r.json();
    }).then(function (d) {
      if (!d || !Array.isArray(d.documents) || !d.totals) throw new Error("shape");
      return d;
    }).catch(function (err) {
      var a = attempt || 0;
      if (a < 2 && Date.now() + 700 * (a + 1) + 2000 <= rpcDeadline) {
        return new Promise(function (res) { setTimeout(res, 700 * (a + 1)); })
          .then(function () { return rpc(q, textOnly, a + 1, alts); });
      }
      throw err;
    });
  }

  function highlight(p, text, tokens) {
    var lower = text.toLowerCase(), i = 0;
    var marks = [];
    tokens.forEach(function (t) {
      var from = 0, k;
      while (t && (k = lower.indexOf(t, from)) >= 0) { marks.push([k, k + t.length]); from = k + t.length; }
    });
    marks.sort(function (a, b) { return a[0] - b[0]; });
    marks.forEach(function (m) {
      if (m[0] < i) return;
      p.appendChild(document.createTextNode(text.slice(i, m[0])));
      p.appendChild(el("mark", "", text.slice(m[0], m[1])));
      i = m[1];
    });
    p.appendChild(document.createTextNode(text.slice(i)));
  }

  function explorerHref(q, textOnly) {
    var u = new URLSearchParams();
    u.set("q", q);
    if (textOnly) u.set("text", "1");
    if (state.agency) u.set("agency", state.agency);
    if (state.source) u.set("src", state.source);
    return ROOT + "findings/index.html?" + u.toString();
  }

  // ── [필터 위로 2026-11-15 · 대표 선택 'A·B 섞기'] ─────────────────────────────
  // 기관 = 펼친 탭(한 번 누르면 바뀐다) · 문서 종류·기간 = 칩을 누르면 그 자리에서 목록이 열린다
  // (휴대폰은 CSS 가 목록을 화면 아래 시트로 바꾼다). 건수는 서버 패싯 그대로 — 기관 패싯은
  // 자기 조건을 빼고 세므로(153 fac_agency) 탭을 골라도 다른 탭 건수가 사라지지 않는다.
  var barEl = $("sr-bar"), clearBtn = $("sr-clear"), scrimEl = $("sr-scrim");
  var openDd = null, lastD = null;
  function closeMenu(focusChip) {
    if (!openDd) return;
    var dd = openDd; openDd = null;
    var chip = dd.querySelector(".sr-chip"), menu = dd.querySelector(".sr-menu");
    if (chip) chip.setAttribute("aria-expanded", "false");
    if (menu) menu.hidden = true;
    if (scrimEl) scrimEl.hidden = true;
    if (focusChip && chip) chip.focus();
  }
  document.addEventListener("click", function (e) {
    if (openDd && !openDd.contains(e.target)) closeMenu(false);
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && openDd) closeMenu(true);
  });
  if (scrimEl) scrimEl.addEventListener("click", function () { closeMenu(false); });
  function pick(key, v, rerun) {
    closeMenu(false);
    if (state[key] === v) return;
    state[key] = v; syncUrl();
    // 응답이 느려도 고른 조건이 바로 보이게 — 직전 건수로 탭·칩을 먼저 다시 그린다.
    if (lastD) renderFilters(lastD, rerun);
    rerun();
  }
  function renderTabs(fs, rows, rerun) {
    fs.textContent = "";
    var opts = (rows || []).filter(function (r) { return r.c > 0 || r.v === state.agency; });
    if (state.agency && !opts.some(function (o) { return o.v === state.agency; })) opts.push({ v: state.agency, c: 0 });
    var total = (rows || []).reduce(function (n, r) { return n + (r.c || 0); }, 0);
    [{ v: "", c: total }].concat(opts).forEach(function (o) {
      var b = el("button", "sr-tab", o.v ? label(AGENCY_LABEL, o.v) : _t("전체"));
      b.type = "button";
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", state.agency === o.v ? "true" : "false");
      b.appendChild(el("small", "", fmt(o.c)));
      b.addEventListener("click", function () { pick("agency", o.v, rerun); });
      fs.appendChild(b);
    });
  }
  function renderDropdown(dd, key, rows, map, rerun, base) {   // base: 아무것도 고르지 않은 값의 이름
    base = base || _t("전체");
    if (!dd) return;
    if (openDd === dd) closeMenu(false);
    dd.textContent = "";
    var name = dd.getAttribute("data-name") || "";
    var opts = [{ v: "", c: null }].concat((rows || []).map(function (r) { return { v: r.v, c: r.c }; }));
    if (state[key] && !opts.some(function (o) { return o.v === state[key]; })) opts.push({ v: state[key], c: 0 });
    var on = !!state[key];
    var chip = el("button", "sr-chip" + (on ? " is-on" : ""));
    chip.type = "button";
    chip.setAttribute("aria-haspopup", "listbox");
    chip.setAttribute("aria-expanded", "false");
    if (on) {
      chip.textContent = label(map, state[key]);
      chip.setAttribute("aria-label", name + ": " + label(map, state[key]));
    } else {
      chip.textContent = name + " ";
      chip.appendChild(el("small", "", base));
      chip.setAttribute("aria-label", name + ": " + base);
    }
    var menu = el("div", "sr-menu");
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-label", name);
    menu.hidden = true;
    menu.appendChild(el("h3", "", name));
    opts.forEach(function (o) {
      var b = el("button", "sr-opt", o.v ? label(map, o.v) : base);
      b.type = "button";
      b.setAttribute("role", "option");
      b.setAttribute("aria-selected", state[key] === o.v ? "true" : "false");
      if (o.c != null) b.appendChild(el("small", "", fmt(o.c)));
      b.addEventListener("click", function (e) { e.stopPropagation(); pick(key, o.v, rerun); });
      menu.appendChild(b);
    });
    chip.addEventListener("click", function (e) {
      e.stopPropagation();
      if (openDd === dd) { closeMenu(false); return; }
      closeMenu(false);
      openDd = dd;
      chip.setAttribute("aria-expanded", "true");
      menu.hidden = false;
      if (scrimEl) scrimEl.hidden = false;
      var cur = menu.querySelector('[aria-selected="true"]') || menu.querySelector(".sr-opt");
      if (cur) cur.focus();
    });
    dd.appendChild(chip);
    if (on) {
      var x = el("button", "sr-x", "×");
      x.type = "button";
      x.setAttribute("aria-label", _t("모두 지우기") + " · " + name);
      x.addEventListener("click", function (e) { e.stopPropagation(); pick(key, "", rerun); });
      dd.appendChild(x);
    }
    dd.appendChild(menu);
  }
  function renderFilters(d, rerun) {
    lastD = d;
    var f = (d && d.facets) || {};
    var any = (f.by_agency || []).some(function (r) { return r.c > 0; });
    if (barEl) barEl.hidden = !any && !(state.agency || state.source || state.period);
    renderTabs(fAgency, f.by_agency, rerun);
    renderDropdown(fSource, "source", f.by_source, SOURCE_LABEL, rerun);
    if (fSort) {
      fSort.hidden = !d.sort;
      if (d.sort) renderDropdown(fSort, "sort", [{ v: "new", c: null }], SORT_LABEL, rerun, _t("관련순"));
    }
    // 기간 칸: 월별 분포(by_month — 월 조건을 안 거는 패싯)에서 각 기간의 건수를 더한다.
    if (fPeriod) {
      fPeriod.hidden = periodUnsupported;
      var months = f.by_month || [];
      var sumFrom = function (from) {
        return months.reduce(function (n, r) { return n + (!from || r.v >= from ? (r.c || 0) : 0); }, 0);
      };
      renderDropdown(fPeriod, "period", ["1y", "3y"].map(function (k) {
        return { v: k, c: sumFrom(periodRange(k).slice(0, 7)) };
      }), PERIOD_LABEL, rerun);
    }
    if (clearBtn) {
      clearBtn.hidden = !(state.agency || state.source || state.period);
      clearBtn.onclick = function () {
        closeMenu(false);
        state.agency = ""; state.source = ""; state.period = "";
        syncUrl();
        if (lastD) renderFilters(lastD, rerun);
        rerun();
      };
    }
  }

  function syncUrl() {
    var u = new URLSearchParams();
    if (Q) u.set("q", Q);
    if (state.agency) u.set("agency", state.agency);
    if (state.source) u.set("src", state.source);
    if (state.period) u.set("period", state.period);
    if (state.sort) u.set("sort", state.sort);
    try { history.replaceState(null, "", location.pathname + (u.toString() ? "?" + u.toString() : "")); } catch (e) {}
  }

  function failNote(again) {
    noteEl.hidden = false;
    noteBox("err");
    noteEl.textContent = _t("지적 문장을 불러오지 못했습니다. 잠시 뒤 다시 시도해 주십시오.") + " ";
    var b = el("button", "sr-retry", _t("다시 시도"));
    b.type = "button";
    b.addEventListener("click", again);
    noteEl.appendChild(b);
  }
  function logTerm(n) { if (window.GRM_TERM) window.GRM_TERM.result(Q, n || (bestEl.hidden ? 0 : 1)); }

  // textOnly: 본문만(기본) / 업체명·문서 정보까지(업체가 답이거나 본문 일치가 0건일 때).
  // second: 답과 문장이 모두 없을 때 한 번 더 찾을 말({q, alts, note})을 주는 함수. 한 화면에서 한 번만 쓴다.
  var NONE = { totals: { findings: 0 }, facets: {}, documents: [] };
  function runHits(sq, basisNote, textOnly, alts, none) {
    var seq = ++runSeq;
    hitsEl.textContent = "";
    noteEl.hidden = false;
    noteBox("");
    noteEl.textContent = _t("지적 문장 검색 중");
    setBusy(true);
    allA.href = explorerHref(sq, textOnly);
    advA.href = explorerHref(sq, textOnly);
    var rerun = function () { runHits(sq, basisNote, textOnly, alts, none); };
    if (!URL_ || !KEY) { setBusy(false); noteEl.textContent = _t("지적 문장 검색을 사용할 수 없는 환경입니다."); return; }
    var tokens = sq.toLowerCase().split(/\s+/).filter(function (t) { return t.length >= 1; });
    Promise.all([none ? NONE : rpc(sq, textOnly, 0, alts), _fetchDocPages(ASSET_ROOT)]).then(function (res) {
      if (seq !== runSeq) return;
      var d = res[0];
      // 옛 함수(153 적용 전)는 월 범위를 한 달 값으로 읽어 0건을 낸다. 월별 분포에는 그 기간
      // 행이 있는데 결과가 0 이면 기간 축을 끄고 다시 부른다(화면이 먼저 배포돼도 안전).
      var pr = periodRange(state.period).slice(0, 7);
      if (pr && !d.totals.findings && ((d.facets && d.facets.by_month) || []).some(function (r) { return r.v >= pr && r.c; })) {
        periodUnsupported = true;
        state.period = "";
        syncUrl();
        rerun();
        return;
      }
      if (textOnly && !d.totals.findings && !state.agency && !state.source && !state.period) {
        runHits(sq, basisNote, false);
        return;
      }
      if (!d.totals.findings && second && !state.agency && !state.source && !state.period) {
        return certFirms.then(function () {
          var next = seq === runSeq && second && second();
          second = null;
          if (!next) return d;
          runHits(next.q, next.note, false, next.alts);
        });
      }
      return d.totals.findings ? d : certFirms.then(function () { return d; });
    }).then(function (d) {
      if (!d || seq !== runSeq) return;
      setBusy(false);
      hitsEl.textContent = "";
      hitsH.textContent = _t("지적 문장 {n}건", { n: fmt(d.totals.findings) });
      renderFilters(d, rerun);
      // [212] 검색어 모으기(켜진 빌드에서만 있다). 문장이 없어도 용어·업체 답이 나왔으면 0건이 아니다.
      logTerm(d.totals.findings);
      var rows = [];
      d.documents.forEach(function (doc) {
        (doc.findings || []).forEach(function (f) { rows.push({ doc: doc, f: f }); });
      });
      // 먼저 보이는 문장은 짧고 온전한 것(대표 확정안 3) — 가림 표기((b)(4))·판독 누락·긴 문단은
      // 뒤로 보낸다. 같은 묶음 안에서는 서버 순서(최신순)를 지킨다.
      var rough = function (row) {
        var t = _bodyText(row.f);
        // 판독이 깨진 OCR 문장(`~r> (.iJ)` 같은 기호 잔해)도 가림 표기와 같이 뒤로.
        var junk = (t.match(/[~<>{}|^]/g) || []).length;
        return (/\(b\)\s*\(\d\)|판독 누락|�|\(\.\w+\)/.test(t) || junk >= 2 ? 2 : 0) +
          (t.length > 260 ? 1 : 0);
      };
      rows = rows.map(function (r, i) { return { r: r, i: i, k: rough(r) }; })
        .sort(function (a, b) { return a.k - b.k || a.i - b.i; })
        .map(function (x) { return x.r; }).slice(0, 10);
      if (!rows.length && certHits.length && !(state.agency || state.source || state.period)) {
        noteEl.hidden = true;   // 업체를 찾았다 — '검색어를 바꿔 보라'는 안내는 맞지 않는다.
        return;
      }
      if (!rows.length) {
        // 0건: 무엇이 없는지 적고, 바로 가 볼 곳 두 군데만 둔다.
        noteBox("zero");
        noteEl.textContent = _t("이 검색어로 찾은 글이 없습니다. 띄어쓰기나 영문 표기를 바꿔 다시 찾아 보십시오.");
        var acts = el("span", "sr-acts");
        [[_t("업체"), "findings/firm/"], [_t("용어사전"), "glossary/"]].forEach(function (x) {
          var a = el("a", "", x[0]);
          a.href = ROOT + x[1];
          acts.appendChild(a);
        });
        noteEl.appendChild(acts);
        return;
      }
      say(basisNote);
      rows.forEach(function (row) {
        var li = el("li", "sr-hit");
        var p = el("p");
        highlight(p, _bodyText(row.f), tokens);
        li.appendChild(p);
        var meta = el("span", "sr-meta");
        var bits = [label(SOURCE_LABEL, kindOf(row.doc.source || row.f.source || "", row.doc.document_type || row.f.document_type)), row.doc.firm_name || "", row.doc.published_date || ""];
        meta.appendChild(document.createTextNode(bits.filter(Boolean).join(" · ")));
        var href = _docPageHref(ROOT, row.doc.document_id);
        var a = el("a", "", href ? _t("문서 보기") : _t("원문"));
        a.href = href || row.doc.evidence_url || "#";
        if (!href) { a.rel = "noopener"; a.target = "_blank"; }
        if (a.href && a.getAttribute("href") !== "#") { meta.appendChild(document.createTextNode(" · ")); meta.appendChild(a); }
        li.appendChild(meta);
        hitsEl.appendChild(li);
      });
    }).catch(function () {
      if (seq !== runSeq) return;
      setBusy(false);
      hitsEl.textContent = "";
      failNote(rerun);
    });
  }

  // ── [2026-12-28] 용어·낱말 검색 ─────────────────────────────────────────────
  // 검색어를 낱말로 나누고, 낱말마다 같은 뜻의 국문·영문 표기를 함께 찾는다(국문 글·원문 둘 다). 띄어 쓴 낱말이
  // 여럿이면 같은 글에 모두 있는 것만. 표기 묶음 = 용어사전 이름 + web/data/search_synonyms.json.
  var SW = null, wordIndex = null;
  var HAN = /^[가-힣]+$/; /* i18n-ignore */
  var HANP = /\([^)]*[가-힣]/; /* i18n-ignore */
  var JOSA = /(?:에서|으로|[의을를은는이가에와과로])$/; /* i18n-ignore */
  var SRC_WORDS = [["FDA 483", /^(?:form )?(?:fda )?483s?$/i], ["FDA Warning Letter", /^(?:경고서한|워닝레터|warning letters?)$/i], /* i18n-ignore */
    ["MFDS|admin-action", /^행정처분$/], ["MFDS|gmp-inspection", /^(?:식약처 ?)?실사$/]]; /* i18n-ignore */
  function buildWordIndex(lk) {
    if (wordIndex) return wordIndex;
    var ix = wordIndex = { syn: {}, soft: {}, same: {}, term: {} };
    var add = function (m, k, v) { if (k.length >= 2 || HAN.test(k)) (m[k] = m[k] || []).push(v); };
    SW.groups.forEach(function (g) {   // 맨 앞의 '=' : 넓히지 않고 그대로 같은 말
      var same = g.charAt(0) === "=", f = (same ? g.slice(1) : g).split("|");
      var use = f.filter(function (x) { return x.charAt(0) !== "~"; });   // '~' 말은 치면 알아듣되, 다른 말을 칠 때 찾는 말로 쓰지 않는다
      f.forEach(function (x) { var k = compact(x.replace("~", "")); add(ix.syn, k, use); if (same) add(ix.same, k, use); });
    });
    SW.soft.forEach(function (g) { var f = g.split("|"); f.forEach(function (x) { add(ix.soft, compact(x), f); }); });
    (lk.terms || []).forEach(function (t) {
      var names = [t.n].concat(String(t.m || "").split(" | ")), seen = {};
      names.concat(t.x ? t.x.split(" | ") : []).forEach(function (n) {
        var inner = (/\(([^()]+)\)/.exec(n) || ["", ""])[1];
        [n].concat(nameForms(n)).forEach(function (x) {
          if (x === inner && !/^[A-Za-z0-9&\-]+$/.test(x)) return;   // '재시험(OOS 조사)' 의 괄호는 이름이 아니라 설명이다
          var k = compact(x);
          if (!seen[k]) { seen[k] = 1; add(ix.term, k, names); }
        });
      });
    });
    return ix;
  }
  function termForms(names) {
    var out = [];
    names.forEach(function (n) {
      nameForms(n).filter(function (y) { return !HANP.test(n) || n.indexOf("(" + y) < 0; })
        .concat(/[()]/.test(n) ? [] : [n]).forEach(function (y) { if (compact(y).length >= 2) out.push(y); });
    });
    return out;
  }
  // only = 검색어가 이 말 하나뿐. 그때는 넓은 묶음('주사용수' → 정제수·용수)을 쓰지 않고 그대로 같은 말만 쓴다.
  function wordGroup(ix, w, only) {
    var k = compact(w), alts = [w], syn = ix.syn[k], term = ix.term[k], soft = ix.soft[k], same = ix.same[k];
    if (!syn && !term && soft) return { w: w, a: [].concat.apply(alts, soft), soft: true, known: true };
    var use = only && (same || term) ? (same || []) : (syn || []);
    use.forEach(function (f) { alts = alts.concat(f); });
    var terms = (term || []).slice(0, 2);
    if (same) same.forEach(function (f) { f.forEach(function (x) { terms = terms.concat((ix.term[compact(x)] || []).slice(0, 1)); }); });
    if (only && term && !same) terms.slice().forEach(function (names) {   // 용어 이름으로 치든 같은 말로 치든 같은 묶음
      termForms(names).forEach(function (x) { (ix.same[compact(x)] || []).forEach(function (f) { alts = alts.concat(f); }); });
    });
    terms.forEach(function (names) { alts = alts.concat(termForms(names)); });
    var seen = {};
    String((SW.drop || {})[k] || "").split("|").forEach(function (x) { if (x) seen[x] = 1; });   // 용어 이름에 함께 든 딴 물질·딴 시험
    alts = alts.map(function (x) { return String(x).toLowerCase().replace(/\s+/g, " ").trim(); }).filter(function (x) { return x && !seen[x] && (seen[x] = 1); });
    return { w: w, a: alts.slice(0, 60), known: !!(syn || term) };
  }
  // 조항: '21 CFR 211.192' · '211.113(b)' · '별표 1 제3.2호'
  function clauseGroups(q) {
    var out = [];
    q = q.replace(/(?:21\s*cfr\s*|\bcfr\s*|\b)(?:part\s*)?(?:§+\s*)?(\d{2,4}\.\d{1,3})((?:\s*\([a-z0-9]{1,3}\))*)/gi, function (m, no, par) {
      if (+no.split(".")[0] < 11) return m;
      par = par.replace(/\s+/g, "").toLowerCase();
      // 항까지 친 것이 없으면 조 번호로 다시 찾는다(211.192 처럼 항이 없는 조도 있다) — relax 의 up.
      out.push({ w: no + par, a: [no + par], k: ["cfr_refs", "21 CFR " + no + par], known: true, up: par ? { w: no, a: [no], k: ["cfr_refs", "21 CFR " + no], known: true } : null });
      return " ";
    });
    q = q.replace(/별표\s*(\d+)\s*(?:제\s*)?(\d+(?:\.\d+)*)\s*(?:호|목)?/g, function (m, b, no) { /* i18n-ignore */
      out.push({ w: m.trim(), a: ["별표 " + b + " 제" + no + "호"], k: ["mfds_refs", "[별표 " + b + "] 제" + no + "호", "[별표 " + b + "] " + no], known: true }); /* i18n-ignore */
      return " ";
    });
    q = q.replace(/별표\s*(\d+(?:의\s*\d+)?)(?=\s|$)/g, function (m, b) { /* i18n-ignore */
      b = b.replace(/\s+/g, "");
      out.push({ w: "별표 " + b, a: ["별표 " + b], rx: "별표 ?" + b.replace("의", " ?의 ?") + "([^의0-9]|$)", rxe: "", known: true }); /* i18n-ignore */
      return " ";
    });
    return { groups: out, rest: q };
  }
  function buildPlan(lk, q) {
    if (!lk || !SW) return null;
    var ix = lk.ix || (lk.ix = buildWordIndex(lk)), plan = { groups: [], firms: null, agency: "", source: "" };
    var c = clauseGroups(q);
    plan.groups = c.groups;
    var w = c.rest.split(/[\s,/·+]+/).filter(function (x) { return /[a-z0-9가-힣]/i.test(x); }); /* i18n-ignore */
    var many = w.length + c.groups.length > 1, srcAt = null;
    for (var i = 0; i < w.length;) {
      var took = 0;
      for (var n = Math.min(5, w.length - i); n >= 1 && !took; n--) {
        var ph = w.slice(i, i + n).join(" "), k = compact(ph), all = n === w.length && !c.groups.length, fm;
        var ag = many && !plan.agency && (lk.agencies || []).filter(function (a) {
          return String(a.m || "").split(" | ").some(function (x) { return compact(x) === k; }); })[0];
        var src = many && !plan.source && SRC_WORDS.filter(function (s) { return s[1].test(ph); })[0];
        if (src) { plan.source = src[0]; srcAt = { i: plan.groups.length, w: ph }; took = n; }
        else if (ag) { plan.agency = ag.v; took = n; }
        else if (ix.syn[k] || ix.term[k] || ix.soft[k]) { plan.groups.push(wordGroup(ix, ph, all)); took = n; }
        else if (many && !all && FN && !plan.firms && k.length >= 2 && (fm = readNames(firmIdx, lk, FN, ph)) && fm.list.length) { plan.firms = fm; took = n; }
      }
      if (!took) {
        var one = w[i], cut = one.replace(JOSA, ""), ck = compact(cut), done = false;
        if (cut !== one && cut.length >= 2 && (ix.syn[ck] || ix.term[ck])) { plan.groups.push(wordGroup(ix, cut, !many)); done = true; }
        if (!done && HAN.test(one) && one.length >= 4) {   // '청정실차압' → 청정실 + 차압
          for (var j = one.length - 2; j >= 2 && !done; j--) {
            var a = one.slice(0, j), b = one.slice(j);
            if ((ix.syn[a] || ix.term[a]) && (ix.syn[b] || ix.term[b] || ix.soft[b])) {
              plan.groups.push(wordGroup(ix, a), wordGroup(ix, b)); done = true;
            }
          }
        }
        if (!done) plan.groups.push(wordGroup(ix, one));
        took = 1;
      }
      i += took;
    }
    // '휴온스 실사' 는 문서 종류지만 '원료업체 실사 미실시' 의 실사는 찾는 낱말이다 — 버리지 않는다.
    if (srcAt && plan.groups.length && srcAt.w === "실사") { /* i18n-ignore */
      plan.source = "";
      plan.groups.splice(srcAt.i, 0, wordGroup(ix, srcAt.w));
    }
    plan.groups = plan.groups.slice(0, 6);
    return plan.groups.length || plan.firms ? plan : null;
  }

  // 표기 → 정규식. 서버(PostgreSQL)와 화면(칠하기)이 같은 기준: 영문은 낱말 단위(여러 낱말이면 끝말의 -ing·-s 를 떼고
  // 앞머리), 짧은 한글(3자까지)은 낱말 첫머리, 긴 한글은 어디에 붙어 있어도, 한글 띄어쓰기는 무시.
  function formRx(x) {   // [무리, 정규식] — 무리: e 영문 낱말 첫머리 · h 짧은 한글 첫머리 · k 그 밖의 한글
    x = x.replace(/\*$/, "");
    if (/[가-힣]/.test(x)) { /* i18n-ignore */
      var c = compact(x), solid = !/\s/.test(x) && HAN.test(x) && c.length > 3;
      var pre = (SW && SW.not_after || {})[c];   // '폴리에틸렌글리콜' 은 에틸렌글리콜이 아니다
      return [c.length <= 3 ? "h" : "k", (pre ? "(^|[^" + pre + "])" : "") + (solid ? c.split("").map(rxCh).join(" ?") : x.split(/\s+/).map(function (w) { return w.split("").map(rxCh).join(""); }).join(" ?")), c, solid];
    }
    var p = x.split(/[\s\-]+/).filter(Boolean), last = p[p.length - 1], tail = "";
    if (p.length > 1 && last.length > 4) {
      var st = last.replace(/(?:ing|ies|y|es|s|ed)$/, "");
      if (st.length >= 4) p[p.length - 1] = st; else tail = "s?($|[^a-z0-9])";
    } else tail = /\)$/.test(x) ? "" : /s$/.test(x) ? "($|[^a-z0-9])" : "s?($|[^a-z0-9])";
    return ["e", p.map(function (w) { return w.split("").map(rxCh).join(""); }).join("[ -]+") + tail];
  }
  function rxCh(c) { return /[a-z0-9가-힣]/.test(c) ? c : /[\^\]\\"]/.test(c) ? "." : "[" + c + "]"; } /* i18n-ignore */
  // 같은 무리끼리 앞 조건을 한 번만 적는다 — 줄마다 따로 적으면 서버가 눈에 띄게 느리다.
  function groupRx(g, enOnly) {
    var key = enOnly ? "rxe" : "rx";
    if (g[key] != null) return g[key];
    var box = { e: [], h: [], k: [] }, seen = {}, n = 0;
    var f = g.a.filter(function (x) { return !enOnly || !_HANGUL.test(x); }).map(formRx);
    f.filter(function (x) {   // 띄어 쓴 꼴이 있으면 붙여 쓴 꼴은 그 안에 든다
      return !(x[3] && f.some(function (y) { return y !== x && !y[3] && y[2] === x[2]; }));
    }).forEach(function (x) { if (!seen[x[1]] && n < 30) { seen[x[1]] = 1; n++; box[x[0]].push(x[1]); } });
    var out = [];
    if (box.e.length) out.push("(^|[^a-z0-9])(" + box.e.join("|") + ")");
    if (box.h.length) out.push("(^|[^가-힣])(" + box.h.join("|") + ")"); /* i18n-ignore */
    return (g[key] = out.concat(box.k).join("|"));
  }
  // 원문 칸의 한글은 식약처 글에만 있다 — 나머지는 영문 표기만 찾는다(느려지지 않게).
  function groupCond(g, shown) {   // shown: 화면에 보이는 말의 글만(첫 화면용 — 훑는 칸이 하나라 빠르다)
    if (shown) return (_isEn ? "finding_text" : "finding_text_ko") + '.imatch."' + (_isEn && groupRx(g, true) || groupRx(g)) + '"';
    var en = groupRx(g, true), c = _isEn ? [] : ['finding_text_ko.imatch."' + groupRx(g) + '"'];
    if (en || _isEn) c.push('finding_text.imatch."' + (en || groupRx(g)) + '"');
    if (!_isEn && groupRx(g) !== en) c.push('and(agency.eq.MFDS,finding_text.imatch."' + groupRx(g) + '")');
    if (g.k) g.k.slice(1).forEach(function (v) { c.push(g.k[0] + '.cs."[\\"' + v + '\\"]"'); });
    return "or(" + c.join(",") + ")";
  }
  var READY = 3, PAGE = 1000, MAXROWS = 5000, WINDOW = 40, WIDE = 60;   // 낱말이 여럿이면 더 넓게 읽어 한자리에 모인 글을 앞에 둔다
  function termRows(groups, plan, ahead) {
    var LIGHT = "finding_id,source,document_type,agency,published_date,firm_name,firm_key";
    var tail = (_isEn ? "&original_is_english=is.true" : "") + (plan.agency ? "&agency=eq." + encodeURIComponent(plan.agency) : "")
      + (plan.firms ? "&firm_key=" + encodeURIComponent(inList([].concat.apply([], plan.firms.list.map(function (f) { return f.keys; })))) : "")
      + "&order=published_date.desc.nullslast,finding_id&limit=";
    function where(shown) { return groups.length ? "&and=" + encodeURIComponent("(" + groups.map(function (g) { return groupCond(g, shown); }).join(",") + ")") : ""; }
    var cond = where() + tail;
    var base = "findings?select=" + LIGHT + cond + PAGE;
    // 첫 화면은 화면에 보이는 말의 글에서 먼저 골라 그리고(ahead), 전체 목록은 나란히 받아 건수와 나머지에 쓴다.
    // 한 낱말이면 경고서한은 뒤로 — 긴 글이 흔한 말(CAPA 등)을 스치듯 적는 일이 많다.
    var early = !!groups.length && !plan.agency && !plan.firms && !plan.source && !groups.some(function (g) { return g.k; });
    var size = groups.length > 1 ? WIDE : WINDOW, list = early && rest(base);
    if (list) list.catch(function () {});   // 실패는 아래에서 다룬다
    var first = ahead ? rest("findings?select=" + LIGHT + (early && !_isEn ? "" : ",finding_text") + ",finding_text_ko,evidence_url,document_id"
      + (early && groups.length === 1 ? "&document_type=neq.warning-letter" : "") + (early ? where(true) + tail : cond) + size)
      .then(function (t) {
        fillText(t, t, early);
        if (ahead !== true && !plan.source && t.length >= (early ? READY : size)) ahead(t);
        return t;
      }).catch(function () { return null; }) : Promise.resolve(null);
    // 천 줄이 차면 두 쪽씩 더 읽는다. 건수를 따로 묻지 않는 것은 서버가 전체를 한 번 더 훑기 때문이다.
    function more(a) {
      if (a.length % PAGE || !a.length) return a;
      if (a.length >= MAXROWS) { a.wide = true; return a; }   // 너무 넓은 말 — 종전 검색(서버가 센다)으로
      return Promise.all([0, 1].map(function (i) { return rest(base + "&offset=" + (a.length + i * PAGE)); })).then(function (r) {
        var n = r[0].length + r[1].length;
        a = a.concat(r[0], r[1]);
        return n === 2 * PAGE ? more(a) : a;
      });
    }
    return first.then(function (t) {
      if (!early && t && t.length < size) return t;
      return (list || rest(base)).then(more).then(function (a) { if (t) fillText(a, t, early); return a; });
    }).then(function (a) {
      if (!plan.source) return a;
      if (a.wide) return a;
      return a.filter(function (x) { return x.source === plan.source || kindOf(x.source, x.document_type) === plan.source; });
    });
  }
  // 함께 있는 글이 없으면 낱말을 빼 본다: 표에 없는 말부터, 그다음 하나씩. 남은 것 가운데 가장 좁은 말(3건 이상 먼저)이 답이다.
  function relax(groups, plan) {
    if (groups.some(function (g) { return g.up; })) {   // 211.192(a) → 211.192
      var up = groups.map(function (g) { return g.up || g; });
      return termRows(up, plan, true).then(function (rows) { return rows.length ? { rows: rows, groups: up } : relax(up, plan); });
    }
    if (groups.length < 2) return Promise.resolve(null);
    var known = groups.filter(function (g) { return g.known; });
    if (known.length && known.length < groups.length) {
      return termRows(known, plan, true).then(function (rows) { return rows.length ? { rows: rows, groups: known } : relax(known, plan); });
    }
    var sets = groups.length > 4 ? groups.map(function (g) { return [g]; })
      : groups.map(function (g, i) { return groups.filter(function (x, j) { return j !== i; }); });
    sets = sets.filter(function (s) { return !s.every(function (g) { return TOO_WIDE.test(g.w); }); });
    if (!sets.length) return Promise.resolve(null);
    return Promise.all(sets.map(function (s) { return termRows(s, plan); })).then(function (res) {
      var top = null, cost = function (n) { return n < 3 ? 1e6 - n : n; };
      res.forEach(function (rows, i) { if (rows.length && (!top || cost(rows.length) < cost(top.rows.length))) top = { rows: rows, groups: sets[i] }; });
      return top || (sets[0].length > 1 ? relax(sets[0], plan) : null);
    });
  }

  function groupRe(g) { return g.re || (g.re = new RegExp(groupRx(g), "gi")); }
  function findMarks(text, groups) {
    var out = [];
    groups.forEach(function (g, gi) {
      var re = groupRe(g), m;
      re.lastIndex = 0;
      while ((m = re.exec(text)) && out.length < 400) {
        var hit = m[0], s = m.index, e = s + hit.length;
        if (!/[a-z0-9가-힣(]/i.test(hit.charAt(0)) && hit.length > 1) s++; /* i18n-ignore */
        if (!/[a-z0-9가-힣)]/i.test(hit.charAt(hit.length - 1)) && e - s > 1) e--; /* i18n-ignore */
        while (e < text.length && /[a-z]/i.test(text.charAt(e - 1)) && /[a-z]/i.test(text.charAt(e))) e++;
        out.push({ s: s, e: e, g: gi });
        re.lastIndex = Math.max(e, m.index + 1);
      }
    });
    return out.sort(function (a, b) { return a.s - b.s || b.e - a.e; });
  }
  var SPAN = 230;
  // 글에서 친 낱말이 가장 많이 모인 자리를 잘라 온다(저장된 글은 그대로 — 화면에서만 줄인다).
  function excerpt(text, groups) {
    text = text.replace(/\s+/g, " ").trim();
    var marks = findMarks(text, groups), best = { n: 0, s: 0, gap: 0 }, from = 0;
    marks.forEach(function (m, i) {
      var seen = {}, n = 0, gap = 0;
      for (var j = i; j < marks.length && marks[j].e <= m.s + SPAN; j++) if (!seen[marks[j].g]) { seen[marks[j].g] = 1; n++; gap = marks[j].s - m.e; }
      if (n > best.n || (n === best.n && gap < best.gap)) best = { n: n, s: m.s, gap: gap };
    });
    if (best.n && best.s > 60) {
      var back = text.slice(0, best.s), cut = Math.max(back.lastIndexOf(". "), back.lastIndexOf("; "), back.lastIndexOf("다. ")); /* i18n-ignore */
      from = best.s - cut <= 110 && cut >= 0 ? cut + 2 : back.lastIndexOf(" ", best.s - 40) + 1;
      if (from < 2) from = 0;
    }
    return { n: best.n, gap: best.gap, text: text.slice(from).trim(), cut: from > 0, len: text.length, at: marks.length ? marks[0].s : text.length };
  }
  // 화면 언어의 글에 친 낱말이 안 보이면 원문 쪽을 보인다.
  function pickText(x, groups) {
    var a = excerpt(_bodyText(x), groups), alt = _altText(x);
    if (!a.n && alt && !_isEn) { var b = excerpt(alt, groups); if (b.n > a.n) return b; }
    return a;
  }
  function drawMarked(p, x, groups) {
    if (x.cut) p.appendChild(document.createTextNode("… "));
    var i = 0, t = x.text.length > 900 ? x.text.slice(0, 900) + "…" : x.text;
    findMarks(t, groups).forEach(function (m) {
      if (m.s < i) return;
      p.appendChild(document.createTextNode(t.slice(i, m.s)));
      p.appendChild(el("mark", "", t.slice(m.s, m.e)));
      i = m.e;
    });
    p.appendChild(document.createTextNode(t.slice(i)));
  }
  // 지적이 아니라 회신에 넣으라는 목록(경고서한 끝의 정해진 문구)
  var ASK = /제출하라|제공하라|제출하시오|제공하시오|제출하겠다|제공하겠다|[;:.] ?o [가-힣A-Z(]| o [가-힣A-Z(][^]{5,160} o [가-힣A-Z(]|provide the following|in response to this letter/i; /* i18n-ignore */
  // 할 일이나 지적을 줄줄이 늘어놓은 목록 — 낱말은 스치듯 있을 뿐이라 뒤로 둔다.
  function listy(t) { return (t.match(/[;:] ?[-–•·▪] /g) || []).length >= 3; }
  function rough(t) {
    // 가림 표기((b)(4))·판독이 깨진 글(`~r> (.iJ)`)은 뒤로, 그다음 긴 문단.
    return (/\(b\)\s*\(\d\)|판독 누락|�|\(\.\w+\)/.test(t) || (t.match(/[~<>{}|^]/g) || []).length >= 2 ? 2 : 0) + (t.length > 260 ? 1 : 0); /* i18n-ignore */
  }

  // none: 함께 있는 글이 하나도 없을 때 넘겨받는 종전 검색.
  function runTerms(plan, none) {
    var seq = ++runSeq, from = Q, groups = plan.groups.filter(function (g) { return !g.soft; });
    if (!groups.length && !plan.firms) groups = plan.groups;
    hitsEl.textContent = "";
    noteEl.hidden = false; noteBox(""); noteEl.textContent = _t("지적 문장 검색 중");
    setBusy(true);
    allA.href = advA.href = explorerHref(Q, true);
    allA.hidden = true;   // 상세 화면은 세는 방식이 달라 건수가 갈린다 — 여기서 더 보기로 끝까지 본다
    function opts(g) {
      return { seq: seq, sort: true, window: g.length > 1 ? WIDE : WINDOW, typed: g.some(function (x) { return x.k; }) ? null : { a: [g.map(function (x) { return x.w; }).join(" ").toLowerCase()] }, groups: g,
        soft: plan.groups.filter(function (x) { return x.soft; }), name: function (x) { return x.firm_name; } };
    }
    var bare = !state.agency && !state.source && !state.period && !state.sort;
    termRows(groups, plan, bare && function (t) {
      if (seq !== runSeq) return;
      var o = opts(groups); o.preview = true;
      rowList(t, o);
    }).then(function (rows) {
      if (seq !== runSeq) return;
      if (rows.length) return { rows: rows, groups: groups };
      return relax(groups, plan);
    }).then(function (r) {
      if (seq !== runSeq) return;
      if (barEl) barEl.style.visibility = "";
      if (!r || r.rows.wide) { allA.hidden = false; none(!r); return; }
      logTerm(r.rows.length);
      var used = r.groups === groups ? "" : fixed(from, r.groups.map(function (g) { return g.w; }).join(" "));
      var o = opts(r.groups); o.note = used;
      return rowList(r.rows, o);
    }).catch(function () {
      if (seq !== runSeq) return;
      if (barEl) { barEl.style.visibility = ""; barEl.hidden = true; }
      setBusy(false); hitsEl.textContent = "";
      failNote(function () { runTerms(plan, none); });
    });
  }

  if (!Q) { if (input) input.focus(); return; }
  document.title = Q + " · " + document.title;

  var certFirms = null;   // 업체로 읽힐 수 있을 때만 부른다
  var second = null;
  function termNames(t) { return [t.n].concat(String(t.m || "").split(" | ")); }
  // 같은 뜻의 표기 — 용어는 동의어와 사례 검색어, 업체는 회사 꼴을 뺀 이름, 조항은 번호만.
  function altsOf(e, lk, q) {
    var fk = firmKo(lk, q), out = fk ? fk.q.slice() : [];
    if (e && e.kind === "term") {
      out = (e.item.q ? [e.item.q] : []).concat(out, termNames(e.item));
    } else if (e && e.kind === "firm") out.push(bareFirm(e.item.n));
    else if (e && e.kind === "doc") {   // '부속서 1' → annex 1 (문서 제목은 넣지 않는다 — 다른 뜻으로 넓어진다)
      out = [e.item.n].concat(String(e.item.m || "").split(" | ")).filter(function (x) { return x && x !== String(e.item.title || "").toLowerCase(); });
    }
    var self = compact(q);
    var seen = {};
    return out.filter(function (x) {
      var k = compact(x);
      if (k.length < 2 || seen[k] || k === self) return false;
      return (seen[k] = 1);
    }).slice(0, 15);
  }
  function load(u) { return fetch(u).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }); }
  Promise.all([load(LOOKUP), load(ASSET_ROOT + "assets/firm-names.json"), load(ASSET_ROOT + "assets/search-words.json")])
    .then(function (both) {
      var lk = both[0];
      if (!lk || lk.schema !== "grm-lookup/v1") lk = null;
      FN = both[1] && both[1].schema === "grm-firm-names/v1" ? both[1] : null;
      firmIdx = firmIndex(FN);
      SW = both[2] && both[2].schema === "grm-search-synonyms/v1" ? both[2] : null;
      if (lk) lk.names = firmIdx.map(function (f) { return f.n; });
      var ranked = lk ? rankEntities(lk, Q) : [];
      var card = SW && SW.card && SW.card[compact(Q)];   // '품질 리스크 관리' → 용어사전의 '품질위험관리'
      if (card && !(ranked[0] && ranked[0].exact)) {
        card = rankEntities({ terms: lk && lk.terms }, card).filter(function (e) { return e.exact; });
        if (card.length) ranked = card.slice(0, 1).concat(ranked.filter(function (e) { return e.item !== card[0].item; }));
      }
      // 업체 이름으로 읽히면 그 업체들을 나란히 보이고 그 업체들의 글을 보인다. 용어·조항·기관 이름과 같으면 그쪽이 먼저다.
      var other = ranked.filter(function (e) { return e.kind !== "firm"; });
      var firms = FN && URL_ && KEY && !other.some(function (e) { return e.exact; }) ? readNames(firmIdx, lk, FN, Q) : null;
      // 다른 회사 이름으로 읽히지 않게: 옛 이름·줄임말은 지금 이름으로 적합판정도 찾는다.
      certFirms = plainWords(lk) && !firms ? Promise.resolve([]) : fetchCertFirms(firms && firms.q && firms.q[0]);
      if (firms && firms.list.length) { showFirms(firms, lk, other); return; }
      if (firms) {   // 지적은 없고 적합판정만 있는 업체의 다른 이름('Korea United Pharm')
        certFirms.then(function (items) {
          items = certEntities(items, lk, []);
          if (!items.length) { legacy(lk, ranked); return; }
          firms.list = items.map(function (e) { return { n: e.item.n, keys: [e.item.key], f: 0, certs: e.item.certs, rank: 0 }; });
          firms.one = firms.list.length === 1;
          renderFirms(firms, lk);
          runFirms(firms, lk);
        });
        return;
      }
      // 업체 이름의 오타로 보이면, 친 말이 적힌 글과 그 이름의 업체가 정말 없는지 한 번에 묻고 나서 비슷한 업체를 보인다.
      var near = FN && URL_ && KEY && !ranked.length ? nearFirms(firmIdx, lk, FN, Q) : null;
      var plan = near && buildPlan(lk, Q);
      if (!plan || plan.firms || plan.groups.some(function (g) { return g.known; })) { legacy(lk, ranked); return; }
      noteEl.hidden = false; noteEl.textContent = _t("지적 문장 검색 중");
      setBusy(true);
      Promise.all([termRows(plan.groups, plan), certFirms]).then(function (r) {
        if (r[0].length || r[1].length) { legacy(lk, ranked); return; }
        var f = { list: [], one: false, near: true }, seen = {}, sure = near.sure || (near.one && !certDown);
        near.names.forEach(function (n) {
          var x = readNames(firmIdx, lk, FN, n);
          (x ? x.list : []).forEach(function (y) { if (!seen[y.n] && (sure || !x.one || y.rank === 0)) { seen[y.n] = 1; f.list.push(y); } });
        });
        if (!f.list.length) { legacy(lk, ranked); return; }
        if (sure) {
          f.note = fixed(Q, near.names[0]);
          renderFirms(f, lk); runFirms(f, lk); addCerts(f, lk);
          return;
        }
        setBusy(false);
        hitsEl.textContent = "";   // 기다리는 동안 그린 회색 막대를 지운다
        say({ fix: _t("‘{q}’ 결과가 없습니다.", { q: Q }) });
        renderFirms(f, lk);   // 바로 아래 '비슷한 이름의 업체' 칸 — 이름을 누르면 그 업체로 간다
        $("sr-hits-sec").hidden = true;   // 보일 문장이 없으니 빈 제목도 두지 않는다
        logTerm(0);
      }).catch(function () { legacy(lk, ranked); });
      return;
    });
  function showFirms(firms, lk, other) {
        renderFirms(firms, lk);
        renderPills(other.slice(0, 8));
        runFirms(firms, lk);
        addCerts(firms, lk);
        certFirms.then(function (items) {   // 지적은 없고 적합판정만 있는 업체도 같은 자리에
          var add = certEntities(items, lk, []).filter(function (e) {
            return !firms.list.some(function (f) { return f.keys.indexOf(e.item.key) >= 0; });
          });
          if (!add.length) return;
          add.forEach(function (e) { firms.list.push({ n: e.item.n, keys: [e.item.key], f: 0, certs: e.item.certs, rank: 1 }); });
          renderFirms(firms, lk, firms.open);
        });
  }
  // 친 말이 모두 용어·같은 뜻 표·조항에 있으면 업체 이름이 아니다 — 업체 찾기를 부르지 않아 서버가 덜 바쁘다.
  function plainWords(lk) {
    var p = !IS_CHO.test(Q) && buildPlan(lk, Q);
    return !!p && !p.firms && p.groups.every(function (g) { return g.known; });
  }
  function legacy(lk, ranked) {
      var ko = firmKo(lk, Q);   // '화이자' → pfizer 업체들. 한글 이름 그대로인 업체가 있으면 그 뒤에 붙인다.
      if (ko) ko.q.forEach(function (x) {
        rankEntities({ firms: lk.firms }, x).forEach(function (e) {
          if (!ranked.some(function (r) { return r.item === e.item; })) ranked.push(e);
        });
      });
      var bare = !ranked.length && lk ? bareFirm(Q) : "";
      if (bare && bare !== Q) ranked = rankEntities({ firms: lk.firms }, bare);
      var part = !ranked.length && lk && !IS_CHO.test(Q) ? narrow(lk, Q) : null;   // 'OOS investigation' → OOS
      if (part) ranked = [part.e];
      var best = ranked.length ? ranked[0] : null;
      renderBest(best);
      var more = ranked.slice(1, 12);
      if (best && (best.kind === "term" || best.kind === "clause")) {
        (best.item.r || []).forEach(function (r) {
          var t = (lk.terms || []).filter(function (x) { return x.id === r.id; })[0];
          if (t) more.push({ kind: "term", item: t, score: 0 });
        });
      }
      renderPills(more);
      certFirms.then(function (items) {
        certHits = certEntities(items, lk, ranked);
        if (!certHits.length) return;
        if (!best) renderBest(certHits[0]);
        renderPills(more, best ? certHits : certHits.slice(1));
      });
      // 지적 문장 검색어: 초성이면 답의 이름, 용어가 정확히 맞으면 용어 페이지 사례 기준.
      var sq = Q, note = "";
      if (IS_CHO.test(Q)) {
        if (best) {
          sq = (best.kind === "term" && best.item.q) ? best.item.q : best.item.n;
          note = _t("검색 기준: {q}", { q: sq });
        }
      } else if (best && best.kind === "agency") {
        if (!state.agency) { state.agency = best.item.v; syncUrl(); }   // 기관 이름은 문장에서 찾지 않고 그 기관의 지적을 보인다.
        sq = "";
      } else if (ko && ranked[0].kind === "firm" && ranked[0].item.n.indexOf(Q) < 0) {
        sq = ko.q[0];
        note = _t("검색 기준: {q}", { q: sq });
      } else if (best && best.kind === "clause" && /^21 CFR /.test(best.item.n) && !/\(/.test(Q)) {
        sq = best.item.n.slice(7);   // '21CFR211.100'·'CFR 211.22' 처럼 붙여 쓴 꼴은 문장에 없다 — 번호로 찾는다.
      } else if (best && best.kind === "term" && best.named && best.item.q) {
        sq = best.item.q;
        if (compact(sq) !== compact(Q)) note = _t("검색 기준: {q} (용어 페이지 사례와 같은 기준)", { q: sq });
      }
      second = function () {
        if (!lk || IS_CHO.test(Q)) return null;
        var from = Q, to = "", e = best;
        if (!best && !certHits.length) {
          // 업체 이름의 오타는 nearFirms 가 본다 — 여기서는 용어의 오타만 고친다('Daewon' 이 다른 회사 글로 바뀌었다).
          var terms = FN ? { terms: lk.terms, names: lk.names } : lk;
          to = fixLatin(terms, Q) || fixHangul(terms, Q);
          if (FN && to && !/\s/.test(Q) && !(lk.terms || []).some(function (t) { return (t.n + " | " + (t.m || "")).toLowerCase().indexOf(to.toLowerCase()) >= 0; })) to = "";
          if (to) {
            var again = rankEntities(lk, to);
            e = again[0] || null;
            if (e) { renderBest(e); renderPills(again.slice(1, 12)); }
          }
        }
        var alts = altsOf(e, lk, to || Q);
        if (part) { to = part.q; }
        if (!to) to = alts.shift() || "";
        if (!to) return null;
        return { q: to, alts: alts, note: fixed(from, to) };
      };
      var byName = false;   // 문서의 다른 표기까지 이미 함께 찾았다
      var old = function (zero) {
        // 낱말로는 없다: 짧은 영문을 글자로 다시 찾으면 다른 낱말 속에 걸린다('UDI' → audit) — 오타만 보고 끝낸다.
        if (zero && sq && /^[a-z0-9]{1,5}$/i.test(sq)) { runHits(sq, note, false, null, true); return; }
        if (zero && byName) { second = null; runHits(sq, note, false, null, true); return; }
        if (zero) {   // 적합판정만 있는 업체를 찾았으면 글이 없는 것이 답이다
          certFirms.then(function () { runHits(sq, note, false, null, certHits.length > 0); });
          return;
        }
        runHits(sq, note, !(best && (best.kind === "firm" || best.kind === "agency"))); };
      // 초성·기관 이름·문서 제목·(이름표에 없는) 업체 이름은 종전대로, 나머지는 낱말로 나눠 찾는다.
      var plan = URL_ && KEY && !IS_CHO.test(Q) && !(best && best.exact && /^(?:firm|agency|doc)$/.test(best.kind) && !clauseGroups(Q).groups.length) ? buildPlan(lk, Q) : null;
      if (best && best.exact && best.kind === "doc" && URL_ && KEY && SW && !(plan && plan.groups.length)) {   // '부속서 1'·'ICH Q9' — 그 문서를 적는 다른 꼴도 함께
        byName = true;
        plan = { groups: [{ w: Q, a: [Q.toLowerCase()].concat(altsOf(best, lk, Q)).filter(function (x) { return x.length > 1; }), known: true }], firms: null, agency: "", source: "" };
      }
      if (!plan) { old(); return; }
      if (plan.firms && !best) { renderFirms(plan.firms, null); }
      runTerms(plan, old);
  }
})();
