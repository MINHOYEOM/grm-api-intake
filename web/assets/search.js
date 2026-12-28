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
  var input = $("sr-q"), bestEl = $("sr-best"), hitsEl = $("sr-hits"), noteEl = $("sr-note");
  var hitsH = $("sr-hits-h"), allA = $("sr-all"), advA = $("sr-adv");
  var moreEl = $("sr-more"), pillsEl = $("sr-pills");
  var fAgency = $("sr-f-agency"), fSource = $("sr-f-source"), fPeriod = $("sr-f-period");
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

  var params = new URLSearchParams(location.search);
  var Q = (params.get("q") || "").trim().slice(0, 120);
  var PERIODS = { "1y": 12, "3y": 36 };
  var state = { agency: params.get("agency") || "", source: params.get("src") || "",
    period: PERIODS[params.get("period")] ? params.get("period") : "" };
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
  function compact(s) {
    return String(s || "").toLowerCase().normalize("NFC").replace(/[\s\-_·.,()\[\]{}'"\/:;§]+/g, "");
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
  function nameForms(n) {
    var out = [], m = /^(.*?)\s*\(([^()]+)\)\s*(.*)$/.exec(n);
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
    if (!/^[a-z0-9+\-]{1,4}$/i.test(q)) return false;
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
        else if (hasForm(n, qc)) sc = 95;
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
      if (got.length > 1) got = [];
    }
    return got[0] || null;
  }

  // ── [2026-12-28] 업체 이름으로 읽기 ────────────────────────────────────────
  // 이름표(assets/firm-names.json)는 공개 지적이 있는 업체 전부다. 여기서 하는 일은 '같은 이름의 다른 표기'를
  // 맞추는 것뿐이다: 회사 꼴((주)·Inc.) · 띄어쓰기 · 영문 글자와 한글 읽기(LG↔엘지) · 한글 이름의 로마자(Dong-A↔동아).
  // 이름이 비슷하기만 한 업체는 합치지 않는다 — 이름마다 따로 보이고 건수도 따로 센다.
  var LETTER = { a: "에이", b: "비", c: "씨", d: "디", e: "이", f: "에프", g: "지", h: "에이치", i: "아이", j: "제이", k: "케이", l: "엘", m: "엠", n: "엔", o: "오", p: "피", q: "큐", r: "알", s: "에스", t: "티", u: "유", v: "브이", w: "더블유", x: "엑스", y: "와이", z: "제트" }; /* i18n-ignore */
  // 영문으로 친 국내 업체 이름의 뒷말('LG Chem' → 엘지화학). 앞이 글자 이름(LG·SK·HK)일 때만 쓴다.
  var KO_TAIL = { chem: ["화학", "케미칼"], chemical: ["화학", "케미칼"], chemicals: ["화학", "케미칼"], pharma: ["제약", "팜", "파마"], pharmaceutical: ["제약"], pharmaceuticals: ["제약"], bio: ["바이오"], biotek: ["바이오텍"], bioscience: ["바이오사이언스"], biopharm: ["바이오팜"], biopharmaceuticals: ["바이오팜"], "life science": ["생명과학"], "life sciences": ["생명과학"], healthcare: ["헬스케어"] }; /* i18n-ignore */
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
    return s.replace(/[^a-z]/g, "").replace(/ch/g, "j").replace(/k/g, "g").replace(/t/g, "d").replace(/p/g, "b").replace(/r/g, "l")
      .replace(/yeo|you/g, "yu").replace(/eo|oo|wo+/g, "u").replace(/eu/g, "u").replace(/([a-z])\1+/g, "$1").replace(/([bdgjs])\1/g, "$1");
  }
  function rr(ko) {
    var out = "";
    for (var i = 0; i < ko.length; i++) {
      var c = ko.charCodeAt(i) - 0xac00;
      if (c < 0 || c > 11171) return "";
      out += RR1[Math.floor(c / 588)] + RR2[Math.floor(c % 588 / 28)] + RR3[c % 28];
    }
    return rrFold(out);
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
        else if ((f.en + " ").indexOf(w + " ") === 0 || (w.length >= 6 && / /.test(w) && f.en.indexOf(w) === 0)) add(f, 1);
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
        var h = rrFold(head);
        if (h.length >= 5) idx.forEach(function (f) {
          if (!f.ko || !/^[가-힣]+$/.test(f.ko)) return; /* i18n-ignore */
          for (var i = 2; i <= Math.min(5, f.ko.length); i++) {
            if (rr(f.ko.slice(0, i)) !== h) continue;
            var rest = f.ko.slice(i);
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
  function narrow(lk, q) {
    var w = q.split(/\s+/);
    for (var len = w.length - 1; len >= 1; len--) {
      var got = null;
      for (var i = 0; i + len <= w.length; i++) {
        var sub = w.slice(i, i + len).join(" ");
        if (compact(sub).length < 2) continue;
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
    var m = el("span", "sr-meta");
    bits.forEach(function (b, i) { m.appendChild(el("span", "sr-nb", (i ? "· " : "") + b)); if (i < bits.length - 1) m.appendChild(document.createTextNode(" ")); });
    return m;
  }
  function renderFirms(r, lk, open) {
    bestEl.textContent = "";
    bestEl.appendChild(el("span", "sr-kind", KIND_LABEL.firm));
    var box = null;
    r.list.forEach(function (f, i) {
      var big = f.rank === 0 && r.one;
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
  // 업체의 지적은 업체 키로만 읽는다 — 문장 속 우연한 글자 일치가 섞이지 않는다. 먼저 목록(가벼운 칸)을 한 번에
  // 받아 건수·필터를 만들고, 보이는 열 건만 본문을 읽는다.
  function runFirms(r, lk) {
    var seq = ++runSeq, all = [], shown = 10;
    var owner = {};
    r.list.forEach(function (f) { f.keys.forEach(function (k) { owner[k] = f; }); });
    hitsEl.textContent = "";
    noteEl.hidden = false; noteBox(""); noteEl.textContent = _t("지적 문장 검색 중");
    setBusy(true);
    var top = r.list[0], name = bareFirm(plainName(top.n));
    var typed = r.list.some(function (f) { return f.n.toLowerCase().indexOf(Q.toLowerCase()) >= 0; }) ? Q : name;
    allA.href = r.list.length === 1 ? firmHref(top, lk) : explorerHref(typed, false);
    advA.href = explorerHref(typed, false);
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
    function draw() {
      var mine = runSeq = ++seq;
      var rows = all.filter(function (x) { return keep(x, ""); }), part = rows.slice(0, shown);
      renderFilters({ facets: { by_agency: facet("agency", function (x) { return x.agency; }),
        by_source: facet("source", kind),
        by_month: facet("period", function (x) { return String(x.published_date || "").slice(0, 7); }) } },
        function () { shown = 10; draw(); });
      hitsH.textContent = _t("지적 문장 {n}건", { n: fmt(rows.length) });
      if (!part.length) {
        setBusy(false); hitsEl.textContent = "";
        noteEl.hidden = !all.length;
        noteBox("zero"); noteEl.textContent = _t("고른 조건에 맞는 글이 없습니다.");
        return Promise.resolve();
      }
      var need = part.filter(function (x) { return !("finding_text" in x); });
      return Promise.all([need.length ? rest("findings?select=finding_id,finding_text,finding_text_ko,evidence_url,document_id&finding_id="
        + encodeURIComponent(inList(need.map(function (x) { return x.finding_id; })))) : [], _fetchDocPages(ASSET_ROOT)]).then(function (res) {
        if (mine !== runSeq) return;
        var by = {};
        res[0].forEach(function (x) { by[x.finding_id] = x; });
        need.forEach(function (x) { var t = by[x.finding_id] || {}; x.finding_text = t.finding_text || ""; x.finding_text_ko = t.finding_text_ko || ""; x.evidence_url = t.evidence_url; x.document_id = t.document_id; });
        setBusy(false);
        noteEl.hidden = true;
        hitsEl.textContent = "";
        part.forEach(function (x) {
          var li = el("li", "sr-hit"), text = _bodyText(x);
          // 영어 화면에는 한국어 문장을 싣지 않는다 — 문서 종류·업체·날짜와 원문 링크만 둔다.
          if (text && !(_isEn && _HANGUL.test(text))) li.appendChild(el("p", "", text));
          var meta = el("span", "sr-meta");
          meta.appendChild(document.createTextNode([label(SOURCE_LABEL, kind(x)), plainName((owner[x.firm_key] || {}).n || x.firm_name || ""), x.published_date || ""].filter(Boolean).join(" · ")));
          var href = _docPageHref(ROOT, x.document_id);
          if (href || x.evidence_url) {
            var a = el("a", "", href ? _t("문서 보기") : _t("원문"));
            a.href = href || x.evidence_url;
            if (!href) { a.rel = "noopener"; a.target = "_blank"; }
            meta.appendChild(document.createTextNode(" · ")); meta.appendChild(a);
          }
          li.appendChild(meta);
          hitsEl.appendChild(li);
        });
        if (rows.length > shown) {
          var li = el("li", "sr-hit-more"), b = el("button", "sr-retry", _t("더 보기"));
          b.type = "button";
          b.addEventListener("click", function () { shown += 10; b.disabled = true; draw().catch(function () { b.disabled = false; }); });
          li.appendChild(b); hitsEl.appendChild(li);
        }
      });
    }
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
      all = [0, 1].reduce(function (o, k) { return o.concat(rows.filter(function (x) { return owner[x.firm_key] && (r.one && owner[x.firm_key].rank === 0 ? 0 : 1) === k; })); }, []);
      renderFirms(r, lk, r.open);
      logTerm(all.length);
      return draw();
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
  var certHits = [];
  // 적합판정 목록의 이름은 한글이다: 'SK바이오사이언스'·'SK bioscience' → 에스케이바이오사이언스
  function certName(q) {
    if (_HANGUL.test(q)) return koKey(q);
    var m = /^([a-z]{2,4}) ([a-z ]+)$/.exec(enWords(q)), t = m && KO_TAIL[m[2]];
    return t ? spell(m[1]) + t[0] : q;
  }
  function fetchCertFirms() {
    if (!URL_ || !KEY || Q.length < 2 || IS_CHO.test(Q)) return Promise.resolve([]);
    return _fetchT(URL_ + "/rest/v1/rpc/mfds_cert_firm_search", {
      timeoutMs: 5000,
      method: "POST",
      headers: { apikey: KEY, Authorization: "Bearer " + KEY, "Content-Type": "application/json" },
      body: JSON.stringify({ p_q: certName(Q), p_limit: 20 })
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      return d && Array.isArray(d.items) ? d.items : [];
    }).catch(function () { return []; });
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
  function renderDropdown(dd, key, rows, map, rerun) {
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
      chip.appendChild(el("small", "", _t("전체")));
      chip.setAttribute("aria-label", name + ": " + _t("전체"));
    }
    var menu = el("div", "sr-menu");
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-label", name);
    menu.hidden = true;
    menu.appendChild(el("h3", "", name));
    opts.forEach(function (o) {
      var b = el("button", "sr-opt", o.v ? label(map, o.v) : _t("전체"));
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
  function runHits(sq, basisNote, textOnly, alts) {
    var seq = ++runSeq;
    hitsEl.textContent = "";
    noteEl.hidden = false;
    noteBox("");
    noteEl.textContent = _t("지적 문장 검색 중");
    setBusy(true);
    allA.href = explorerHref(sq, textOnly);
    advA.href = explorerHref(sq, textOnly);
    var rerun = function () { runHits(sq, basisNote, textOnly, alts); };
    if (!URL_ || !KEY) { setBusy(false); noteEl.textContent = _t("지적 문장 검색을 사용할 수 없는 환경입니다."); return; }
    var tokens = sq.toLowerCase().split(/\s+/).filter(function (t) { return t.length >= 1; });
    Promise.all([rpc(sq, textOnly, 0, alts), _fetchDocPages(ASSET_ROOT)]).then(function (res) {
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
      noteEl.hidden = !basisNote;
      if (basisNote) noteEl.textContent = basisNote;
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

  if (!Q) { if (input) input.focus(); return; }
  document.title = Q + " · " + document.title;

  var certFirms = fetchCertFirms();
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
  Promise.all([load(LOOKUP), load(ASSET_ROOT + "assets/firm-names.json")])
    .then(function (both) {
      var lk = both[0];
      if (!lk || lk.schema !== "grm-lookup/v1") lk = null;
      FN = both[1] && both[1].schema === "grm-firm-names/v1" ? both[1] : null;
      firmIdx = firmIndex(FN);
      if (lk) lk.names = firmIdx.map(function (f) { return f.n; });
      var ranked = lk ? rankEntities(lk, Q) : [];
      // 업체 이름으로 읽히면 그 업체들을 나란히 보이고 그 업체들의 글을 보인다. 용어·조항·기관 이름과 같으면 그쪽이 먼저다.
      var other = ranked.filter(function (e) { return e.kind !== "firm"; });
      var firms = FN && URL_ && KEY && !other.some(function (e) { return e.exact; }) ? readFirms(firmIdx, lk, FN, Q) : null;
      if (firms) {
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
        return;
      }
      legacy(lk, ranked);
    });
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
          to = fixLatin(lk, Q) || fixHangul(lk, Q);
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
        return { q: to, alts: alts, note: _t("‘{from}’ 결과가 없어 ‘{fixed}’(으)로 찾았습니다.", { from: from, fixed: to }) };
      };
      runHits(sq, note, !(best && (best.kind === "firm" || best.kind === "agency")));
  }
})();
