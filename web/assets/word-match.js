/* [검색 말 맞추기 2026-12-30] 통합 검색(search.js)과 지적 문장 검색(findings.js)이 **함께 쓰는 한 벌**.
 * 검색어를 용어·업체·조항·문서로 읽고, 같은 뜻의 표기를 모으고, 0건일 때 바른 말을 찾는다. 화면도 서버도 모른다.
 * 자료: assets/lookup*.json(용어·업체·조항) · firm-names.json(업체 이름·한글 이름·별칭) · search-words.json(표기 묶음).
 * 두 화면이 다른 답을 내지 않게, 규칙은 여기에만 적는다. */
window.GRM_WORDS = (function () {
  "use strict";
  var _HANGUL = /[가-힣]/; /* i18n-ignore */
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
      if (!best && d.w && d.w.split(" | ").some(function (a) { return norm(a) === nq; })) best = "=";   // 'TRS 1044' → 그 부속서 모두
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
  // 긴 말부터 사전에 있는 말을 고른다. 고른 말이 흔하고(WIDE_LEFT 초과) 겹치지 않는 드문 용어가 함께 있으면 그쪽이 찾는 대상이다.
  var WIDE_LEFT = 200;
  function narrow(lk, q) {
    var w = q.split(/\s+/), top = null;
    for (var len = w.length - 1; len >= 1; len--) {
      var got = null;
      for (var i = 0; i + len <= w.length; i++) {
        var sub = w.slice(i, i + len).join(" ");
        if (compact(sub).length < 2 || TOO_WIDE.test(sub) || (top && i < top.to && i + len > top.at)) continue;
        rankEntities({ terms: lk.terms }, sub).forEach(function (e) {
          var c = e.item.c || 0;
          if (!e.exact || c >= 1000 || (top && (!c || c > WIDE_LEFT))) return;
          if (!got || (top ? c < got.e.item.c : c > (got.e.item.c || 0))) got = { q: sub, e: e, at: i, to: i + len };
        });
      }
      if (got && (top || (got.e.item.c || 0) <= WIDE_LEFT)) return got;
      if (got) { top = got; len++; }   // 같은 길이에도 드문 말이 있는지 한 번 더
    }
    return top;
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

  // 뜻을 묻는 말은 찾는 말이 아니다: 'oos 뜻' · '차압 영어로' · 'legible copy meaning' → 앞의 말만 찾는다(본문에 '뜻' 이 없어 0건이었다).
  var ASK = /^(?:what (?:is|are)(?: an?| the)?|define|definition of|meaning of)\s+|\s+(?:뜻|의미|영어로|의학 ?용어|meaning|definition|full form|pronunciation)(?:\s+in (?:pharma|medical))?[?\s]*$/gi; /* i18n-ignore */
  function plain(q) {
    var s = String(q || "").replace(ASK, " ").trim();
    return compact(s).length >= 2 ? s : q;
  }

  // ── [2026-12-28] 용어·낱말 검색 ─────────────────────────────────────────────
  // 검색어를 낱말로 나누고, 낱말마다 같은 뜻의 국문·영문 표기를 함께 찾는다(국문 글·원문 둘 다). 띄어 쓴 낱말이
  // 여럿이면 같은 글에 모두 있는 것만. 표기 묶음 = 용어사전 이름 + web/data/search_synonyms.json.
  var SW = null, wordIndex = null;   // SW: assets/search-words.json
  var HAN = /^[가-힣]+$/; /* i18n-ignore */
  var HANP = /\([^)]*[가-힣]/; /* i18n-ignore */
  var JOSA = /(?:에서|으로|[의을를은는이가에와과로])$/; /* i18n-ignore */
  var SRC_WORDS = [["FDA 483", /^(?:form )?(?:fda )?483s?$/i], ["FDA Warning Letter", /^(?:경고서한|워닝레터|warning letters?)$/i], /* i18n-ignore */
    ["MFDS|admin-action", /^행정처분$/], ["MFDS|gmp-inspection", /^(?:식약처 ?)?실사$/]]; /* i18n-ignore */
  function buildWordIndex(lk) {
    if (wordIndex) return wordIndex;
    var ix = wordIndex = { syn: {}, soft: {}, same: {}, term: {} };
    var add = function (m, k, v) { if (k.length >= 2 || HAN.test(k)) (m[k] = m[k] || []).push(v); };
    ((SW || {}).groups || []).forEach(function (g) {   // 맨 앞의 '=' : 넓히지 않고 그대로 같은 말
      var same = g.charAt(0) === "=", f = (same ? g.slice(1) : g).split("|");
      var use = f.filter(function (x) { return x.charAt(0) !== "~"; });   // '~' 말은 치면 알아듣되, 다른 말을 칠 때 찾는 말로 쓰지 않는다
      f.forEach(function (x) { var k = compact(x.replace("~", "")); add(ix.syn, k, use); if (same) add(ix.same, k, use); });
    });
    ((SW || {}).soft || []).forEach(function (g) { var f = g.split("|"); f.forEach(function (x) { add(ix.soft, compact(x), f); }); });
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
    String(((SW || {}).drop || {})[k] || "").split("|").forEach(function (x) { if (x) seen[x] = 1; });   // 용어 이름에 함께 든 딴 물질·딴 시험
    alts = alts.map(function (x) { return String(x).toLowerCase().replace(/\s+/g, " ").trim(); }).filter(function (x) { return x && !seen[x] && (seen[x] = 1); });
    return { w: w, a: alts.slice(0, 60), known: !!(syn || term), term: !!term };
  }
  // 조항: '21 CFR 211.192' · '211.113(b)' · '별표 1 제3.2호' · 'C.02.015'(캐나다)
  // e = 조항 연결표(finding_clause)에 적힌 이름. 문서 칸의 표기(k)와 다를 때만 둔다.
  function clauseGroups(q) {
    var out = [];
    q = q.replace(/(?:\bcanada\s+)?\bC\.(\d{2}[A-Z]?\.\d{3})(?:\s*\([a-z0-9]{1,3}\))*(?!\d)/gi, function (m, no) {
      no = "C." + no.toUpperCase();
      out.push({ w: no, a: [no.toLowerCase()], k: ["cfr_refs", "Canada " + no], known: true });
      return " ";
    });
    q = q.replace(/별표\s*(\d+(?:의\d+)?)(?:\s*제\s*|\s+)(\d+(?:의\d+)?(?:\.\d+)*)\s*(?:호|목)?/g, function (m, b, no) { /* i18n-ignore */
      out.push({ w: m.trim(), a: ["별표 " + b + " 제" + no + "호"], k: ["mfds_refs", "[별표 " + b + "] 제" + no + "호", "[별표 " + b + "] " + no], e: ["의약품 등의 안전에 관한 규칙 별표", "[규칙 미상] 별표"].map(function (x) { return x + b + " 제" + no + "호"; }), /* i18n-ignore */
        rx: "별표 ?" + b.replace("의", " ?의 ?") + "[^0-9의] ?(제 ?)?" + no.replace(/\./g, "[.]") + "호?([^0-9.의호]|[.]([^0-9]|$)|$)", rxe: "", known: true }); /* i18n-ignore */
      return " ";
    });
    q = q.replace(/(?:21\s*cfr\s*|\bcfr\s*|\b)(?:part\s*)?(?:§+\s*)?(\d{2,4}\.\d{1,3})((?:\s*\([a-z0-9]{1,3}\))*)/gi, function (m, no, par) {
      if (+no.split(".")[0] < 11) return m;
      par = par.replace(/\s+/g, "").toLowerCase();
      // 항까지 친 것이 없으면 조 번호로 다시 찾는다(211.192 처럼 항이 없는 조도 있다) — relax 의 up.
      out.push({ w: no + par, a: [no + par], k: ["cfr_refs", "21 CFR " + no + par], known: true, up: par ? { w: no, a: [no], k: ["cfr_refs", "21 CFR " + no], known: true } : null });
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
  // 지적 문장 검색이 서버에 나눠 보낼 말: { rx, firms, agency }. rx = 낱말마다 정규식 하나(서버는 소문자로 견준다).
  // 낱말이 하나뿐이거나 조항 번호가 섞인 검색어는 종전대로 찾는다 → null. 문서 종류는 업체 이름과 함께일 때만 나눈다('regeneron 483').
  function splitWords(lk, q) {
    var p = lk && !IS_CHO.test(q) ? buildPlan(lk, q) : null;
    if (!p || (p.source && (!p.firms || p.source.indexOf("|") > 0))) return null;
    var hard = p.groups.filter(function (g) { return !g.soft; });
    if (hard.some(function (g) { return g.k; }) || (!p.firms && hard.length < 2)) return null;
    return { rx: hard.map(function (g) { return groupRx(g).toLowerCase(); }), agency: p.agency, source: p.source,
      firms: p.firms ? [].concat.apply([], p.firms.list.map(function (x) { return x.keys; })) : [] };
  }

  // ── 비슷한 지적 ── 지적 문장 검색에서 결과가 적을 때 한 번 더 찾는 말.
  // 어느 지적에나 나오는 말(NEAR_WIDE)을 빼고 남은 핵심 낱말로 찾는다. 셋 이상이면 하나가 빠진 글까지.
  // groups = 서버에 보낼 정규식(p_groups, 모두 맞아야 한다) · need = 한 문장에 있어야 하는 핵심 낱말 수. 더 찾을 말이 없으면 null.
  var NEAR_SKIP = /^(?:하지|않고|않음|않은|않는|않아|안|못|없이|없음|없는|없다|못함|못한|안함|되지|있음|있는|있다|했다|한|및|등|위한|대한|관련|not|no|without|did|does|do|was|were|is|are|be|been|the|an?|of|and|or|to|in|on|for|with|from|by|at)$/i; /* i18n-ignore */
  var NEAR_WIDE = /^(?:작업|작업자|직원|담당자|인원|시험|검사|조사|절차|기록|기록서|시험기록|기준|기준서|근거|방법|관리|보고|보고서|분석|방지|주기|제조|생산|공정|제품|의약품|품질|설비|시설|장비|문서|자료|검토|평가|계획|시스템|결과|원인|발생|사용|실시|수행|적용|업체|회사|공장|미검토|미작성|operators?|employees?|personnel|staff|tests?|testing|inspections?|investigat(?:ions?|ed?)|procedures?|records?|documents?|documentation|data|criteria|limits?|justification|methods?|controls?|reports?|analysis|prevent|manufacturing|production|process|products?|drugs?|quality|equipment|facility|review(?:ed)?|evaluation|systems?|results?|causes?|used?|performed|conducted|company|firm|missing)$/i; /* i18n-ignore */
  function nearWords(lk, q) {
    var p = lk && !IS_CHO.test(q) ? buildPlan(lk, q) : null;
    if (!p || p.source || p.agency || p.firms || p.groups.some(function (g) { return g.k; })) return null;
    var seen = {}, core = [], wide = [], asked = {}, sp = splitWords(lk, q);
    p.groups.forEach(function (g) {
      if (g.soft || NEAR_SKIP.test(g.w)) return;
      var w = g.w.replace(/(?:하지|되지|하고|하여|하는|하게)$/, ""); /* i18n-ignore */
      if (w !== g.w && w.length >= 2) g = wordGroup(lk.ix, w);      // '소독하지 않고' → 소독
      var rx = groupRx(g).toLowerCase();
      if (!seen[rx]) { seen[rx] = 1; (NEAR_WIDE.test(w) ? wide : core).push(rx); }
    });
    core = core.slice(0, 4);
    var n = core.length, need = n > 2 ? n - 1 : n, groups = core;
    if (!n || (n === 1 && p.groups.length < 2)) return null;
    if (n === 1) groups = [core[0], wide.length ? wide.join("|") : core[0]];   // 서버는 묶음이 둘은 되어야 나눠 찾는다
    if (n > 2) {                                                             // 둘씩 짝지어 모두 맞음 = 하나까지 빠져도 됨
      groups = [];
      core.forEach(function (a, i) { core.slice(i + 1).forEach(function (b) { groups.push(a + "|" + b); }); });
    }
    (sp ? sp.rx : []).forEach(function (x) { asked[x] = 1; });
    if (sp && n <= 2 && sp.rx.every(function (x) { return groups.indexOf(x) >= 0; }) && groups.every(function (x) { return asked[x]; })) return null;   // 방금 찾은 것과 같은 말
    return { groups: groups, core: core, all: core.concat(wide), need: need };
  }
  // 화면에 보이는 글에서 핵심 낱말이 한 문장 안에 가까이(한글 60자·영문 120자) 모였는가 → 그 문장에 든 낱말 수, 아니면 0.
  function nearScore(text, near) {
    var re = near.re || (near.re = near.all.map(function (x) { return new RegExp(x, "g"); }));
    var far = _HANGUL.test(text) ? 60 : 120, best = 0;
    String(text || "").toLowerCase().split(/[.;?!]\s|\n/).forEach(function (line) {
      var at = [], words = 0;
      re.forEach(function (r, i) {
        var m, n = 0;
        r.lastIndex = 0;
        while ((m = r.exec(line)) && m[0] && n < 20) { n++; if (i < near.core.length) at.push([m.index, m.index + m[0].length, i]); }
        if (n) words++;
      });
      if (words <= best) return;
      at.sort(function (a, b) { return a[0] - b[0]; });
      var close = at.some(function (a, i) {
        for (var got = {}, k = 0, j = i; j < at.length && at[j][1] - a[0] <= far; j++) {
          if (!got[at[j][2]]) { got[at[j][2]] = 1; k++; }
          if (k >= near.need) return true;
        }
        return false;
      });
      if (close) best = words;
    });
    return best;
  }

  // 찾아온 글에서 이어 보일 몇 건을 고른다(지적 문장 검색·통합 검색 공용). 첫 핵심 낱말(찾는 대상 — '공조기 필터 교체' 의 공조기)이
  // 있는 글 → 낱말이 많이 모인 글 → 짧은 글 → 서버 순서. 같은 문장은 하나만, 긴 글(경고서한 전문)은 앞자리가 비었을 때만.
  var NEAR_SHOW = 8, NEAR_LONG = 4;
  function nearPick(rows, near, textOf) {
    var head = new RegExp(near.core[0]), list = [], out = [];
    rows.forEach(function (row) {
      var text = textOf(row) || "", n = nearScore(text, near);
      if (n) list.push({ row: row, pairs: letterPairs(text), head: head.test(text.toLowerCase()) ? 1 : 0, n: n, long: text.length > 400 ? 1 : 0, i: list.length });
    });
    list.sort(function (a, b) { return b.head - a.head || b.n - a.n || a.long - b.long || a.i - b.i; });
    list.forEach(function (x) {
      if (out.length < (x.long ? NEAR_LONG : NEAR_SHOW) && !out.some(function (y) { return sameText(x.pairs, y.pairs); })) out.push(x);
    });
    return out.map(function (x) { return x.row; });
  }
  function letterPairs(s) {
    var t = s.replace(/[\s.,;:()\[\]'"“”‘’·\-]+/g, ""), m = Object.create(null);
    for (var i = 0; i < t.length - 1; i++) { var g = t.substr(i, 2); m[g] = (m[g] || 0) + 1; }
    return { m: m, n: Math.max(0, t.length - 1) };
  }
  function sameText(a, b) {   // 두 글자 조각이 열에 여덟 넘게 겹치면 같은 문장의 다른 번역으로 본다
    var both = 0;
    for (var g in a.m) if (b.m[g]) both += Math.min(a.m[g], b.m[g]);
    return a.n > 3 && b.n > 3 && 2 * both / (a.n + b.n) >= 0.8;
  }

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

  // ── 두 화면이 함께 쓰는 읽기 ────────────────────────────────────────────────
  // 받은 세 자료를 건다. 이름표나 표기 묶음이 없으면 그 부분만 빠진다.
  function open(lookup, firmNames, words) {
    var lk = lookup && lookup.schema === "grm-lookup/v1" ? lookup : null;
    FN = firmNames && firmNames.schema === "grm-firm-names/v1" ? firmNames : null;
    firmIdx = firmIndex(FN);
    SW = words && words.schema === "grm-search-synonyms/v1" ? words : null;
    wordIndex = null;
    if (lk) lk.names = firmIdx.map(function (f) { return f.n; });
    return { lk: lk, fn: FN, idx: firmIdx, sw: SW };
  }
  // 검색어가 무엇인가: ranked = 가까운 답(용어·업체·조항·문서·기관), other = 그 가운데 업체가 아닌 것,
  // firms = 업체 이름으로 읽힌 업체들. 용어·조항·기관 이름과 같으면 업체로 읽지 않는다.
  function read(lk, q) {
    var ranked = lk ? rankEntities(lk, q) : [];
    var card = SW && SW.card && SW.card[compact(q)];   // '품질 리스크 관리' → 용어사전의 '품질위험관리'
    if (card && !(ranked[0] && ranked[0].exact)) {
      card = rankEntities({ terms: lk && lk.terms }, card).filter(function (e) { return e.exact; });
      if (card.length) ranked = card.slice(0, 1).concat(ranked.filter(function (e) { return e.item !== card[0].item; }));
    }
    var other = ranked.filter(function (e) { return e.kind !== "firm"; });
    var firms = FN && !other.some(function (e) { return e.exact; }) ? readNames(firmIdx, lk, FN, q) : null;
    return { ranked: ranked, other: other, firms: firms };
  }
  // 용어의 오타. 업체 이름의 오타는 nearFirms 가 본다('Daewon' 이 다른 회사 글로 바뀌었다).
  function fixTerm(lk, q) {
    var terms = FN ? { terms: lk.terms, names: lk.names } : lk;
    var to = fixLatin(terms, q) || fixHangul(terms, q);
    if (FN && to && !/\s/.test(q) && !(lk.terms || []).some(function (t) { return (t.n + " | " + (t.m || "")).toLowerCase().indexOf(to.toLowerCase()) >= 0; })) to = "";
    return to;
  }
  // 겹치는 표기 덜기: 다른 표기를 품은 긴 표기는 짧은 쪽으로 함께 찾힌다. 짧은 영문(OOS)은 낱말로만 맞으니 남을 대신하지 못한다.
  function thin(list) {
    var seen = {};
    list = list.map(function (x) { return String(x || "").replace(/\*$/, "").replace(/\s+/g, " ").trim(); })
      .filter(function (x) { var k = compact(x); return k.length >= 2 && !seen[k] && (seen[k] = 1); });
    return list.filter(function (x) {
      return !list.some(function (y) { return y !== x && !/^[a-z0-9]{1,4}$/i.test(y) && x.toLowerCase().indexOf(y.toLowerCase()) >= 0; });
    });
  }
  // 영문 여러 낱말은 끝말의 꼴바꿈을 떼고 앞머리로 찾는다(contract manufacturing → contract manufactur) — 통합 검색의 formRx 와 같은 규칙.
  function stem(x) {
    if (_HANGUL.test(x) || !/[\s\-]/.test(x)) return x;
    return x.replace(/([a-z]{4,}?)(?:ing|ies|y|es|s|ed)$/i, "$1");
  }
  var MAX_ALTS = 15;   // 서버(findings_search_ranked)는 검색어까지 16개를 받는다
  // 지적 문장 검색이 서버에 보낼 말: { q, alts, show }. show = 화면에 '함께 찾은 표기' 로 적을 것.
  function phrases(lk, q) {
    var none = { q: q, alts: [], show: [] }, qc = compact(q);
    if (!lk || IS_CHO.test(q)) return none;
    var r = read(lk, q), top = r.ranked[0];
    var fk = firmKo(lk, q), names = r.firms && r.firms.list.length ? r.firms.list : null;
    if (names || fk) {
      var n = thin((fk ? fk.q : []).concat((names || []).map(function (f) { return bareFirm(f.n); })));
      if (n.length > MAX_ALTS) return none;
      var same = n.some(function (x) { return compact(x).indexOf(qc) >= 0; });
      // 한글 두세 글자는 다른 이름 속에도 있다('동아' → 일동아드리아마이신) — 읽힌 업체 이름으로만 찾는다.
      if (names && same && /^[가-힣]{2,3}$/.test(qc)) return { q: n[0], alts: n.slice(1), show: [] }; /* i18n-ignore */
      return { q: q, alts: n, show: same ? [] : n };
    }
    var c = clauseGroups(q);
    if (c.groups.length === 1 && !/[a-z0-9가-힣]/i.test(c.rest)) { /* i18n-ignore */
      return { q: c.groups[0].a[0], alts: [], show: [] };   // '21CFR211.100' 은 문장에 없다 — 번호로 찾는다
    }
    var alts = [], g = null;
    if (top && top.exact && top.kind === "doc") alts = [top.item.n].concat(altsOf(top, lk, q));
    else {
      var ix = lk.ix || (lk.ix = buildWordIndex(lk)), plan = buildPlan(lk, q);
      if (ix.term[qc] || ix.syn[qc] || ix.soft[qc]) g = wordGroup(ix, q, true);
      else if (plan && plan.groups.length === 1 && !plan.firms && !plan.agency && !plan.source && plan.groups[0].known) g = plan.groups[0];
      var t = termOf(lk, g ? g.w : q);
      if (t) alts = [t.q || ""].concat(termForms([t.n, t.s || ""].concat(String(t.m || "").split(" | "))));
      // 서버는 한글을 낱말 속에서도 찾는다 — 다른 낱말 속에 흔한 짧은 말('리콜' → 글리콜)은 보내지 않는다.
      var inner = "|" + ((SW || {}).inner || "") + "|";
      if (g) alts = alts.concat(g.a.filter(function (x) { var k = compact(x); return !/^[가-힣]$/.test(k) && inner.indexOf("|" + k + "|") < 0; })); /* i18n-ignore */
    }
    alts = thin([g ? g.w : q].concat(alts)).slice(0, MAX_ALTS);
    if (alts.length === 1 && compact(alts[0]) === qc) alts = [];
    return { q: q, alts: thin(alts.map(stem)), show: alts };
  }
  // 이름이나 표기 하나와 완전히 같은 용어 — 여럿이면 사례가 많은 쪽.
  function termOf(lk, q) {
    var qc = compact(q), best = null;
    if (qc.length < 2) return null;
    (lk.terms || []).forEach(function (t) {
      var names = [t.n, t.s || ""].concat(String(t.m || "").split(" | "), t.x ? t.x.split(" | ") : []);
      if (names.some(function (n) { return n && (compact(n) === qc || hasForm(n, qc)); }) && (!best || (t.c || 0) > (best.c || 0))) best = t;
    });
    return best;
  }
  // 0건일 때 고쳐 찾을 말 하나: 업체 이름의 오타 → 용어의 오타 → 사전에 있는 가장 긴 부분. 없으면 "".
  function repair(lk, q) {
    if (!lk || IS_CHO.test(q)) return "";
    var near = !rankEntities(lk, q).length && nearFirms(firmIdx, lk, FN, q);
    if (near && near.sure) return near.names[0];
    var to = fixTerm(lk, q), part = to ? null : narrow(lk, q);
    return to || (part ? part.q : "");
  }
  // 끝까지 0건일 때 권할 말 — 사전 용어·업체 이름 가운데 검색어에 들어 있거나(가장 긴 것부터) 표기가 가까운 말.
  // 넓은 말(1,000건 이상)은 권하지 않는다. 건수는 부르는 화면이 실제로 세어 보고 0건인 말은 뺀다.
  var WIDE_WORD = 1000;
  function suggest(lk, q) {
    q = String(q || "");
    var qc = compact(q), w = q.trim().split(/\s+/), seen = {}, out = [];
    if (!lk || qc.length < 2) return out;
    var add = function (word, c, rank, id) {
      var k = id ? "t:" + id : compact(word), old = seen[k];   // 같은 용어의 다른 표기는 하나만
      if (!compact(word) || compact(word) === qc || (c || 0) >= WIDE_WORD) return;
      if (!old) { out.push(seen[k] = { q: word, c: c || 0, rank: rank }); return; }
      if (rank < old.rank) { old.q = word; old.rank = rank; }
    };
    var firms = (lk.firms || []).map(function (f) { return { n: bareFirm(f.n), c: f.f }; });
    for (var i = 0; i < w.length; i++) {
      for (var len = 1; len <= w.length - i; len++) {
        var sub = w.slice(i, i + len).join(" "), t = termOf(lk, sub), sc = compact(sub);
        if (t) { add(sub, t.c, 100 - sc.length, t.id); continue; }
        firms.forEach(function (f) { if (compact(f.n) === sc) add(f.n, f.c, 100 - sc.length); });
      }
    }
    var typo = !rankEntities(lk, q).length && nearFirms(firmIdx, lk, FN, q);
    if (typo) typo.names.forEach(function (n) { add(n, 0, 250); });
    // 표기가 가까운 말은 검색어 전체와 낱말 하나하나로 본다(자모 하나 차이, 긴 말은 둘까지).
    var typed = (w.length > 1 ? [qc].concat(w.map(compact)) : [qc]).filter(function (x) { return x.length >= 3; })
      .map(function (x) { var j = jamo(x); return { j: j, max: j.length >= 12 ? 2 : 1 }; });
    var close = function (n, c, id) {
      var nc = compact(n), nj = jamo(nc);
      if (nc.length < 3) return;
      if (qc.indexOf(nc) >= 0) { add(n, c, 200 - nc.length, id); return; }   // 붙여 쓴 '세척밸리데이션기준'
      typed.forEach(function (x) {
        var d = dist(x.j, nj, x.max);
        if (d <= x.max) add(n, c, 300 + d, id);
      });
    };
    (lk.terms || []).forEach(function (t) {
      [t.n, t.s].concat(String(t.m || "").split(" | ")).filter(Boolean).forEach(function (n) {
        if (n.length <= 40) n.split("·").forEach(function (x) { close(x.trim(), t.c, t.id); });
      });
    });
    firms.forEach(function (f) { close(f.n, f.c); });
    return out.sort(function (a, b) { return a.rank - b.rank || b.c - a.c; }).slice(0, 6);
  }
  // 권할 말을 화면이 센다: count(말) → Promise 건수. 돌려주는 값은 Promise [{q, n}] 최대 3개, 실패하면 그 말을 뺀다.
  function offers(lk, q, count) {
    var list = suggest(lk, q), got = [];
    var next = function (from) {
      var part = list.slice(from, from + 3);
      if (!part.length || got.length >= 3) return Promise.resolve(got.slice(0, 3));
      return Promise.all(part.map(function (x) { return count(x.q).then(function (n) { return n || 0; }, function () { return 0; }); })).then(function (n) {
        part.forEach(function (x, k) { if (n[k] > 0 && n[k] < WIDE_WORD) got.push({ q: x.q, n: n[k] }); });
        return next(from + 3);
      });
    };
    return next(0).catch(function () { return []; });
  }

  return { open: open, read: read, phrases: phrases, splitWords: splitWords, plain: plain, nearWords: nearWords, nearScore: nearScore, nearPick: nearPick, groupRx: groupRx, repair: repair, offers: offers, fixTerm: fixTerm,
    compact: compact, bareFirm: bareFirm, spell: spell, koKey: koKey, enWords: enWords, KO_TAIL: KO_TAIL, IS_CHO: IS_CHO, HAN: HAN, TOO_WIDE: TOO_WIDE,
    firmKo: firmKo, readNames: readNames, nearFirms: nearFirms, rankEntities: rankEntities, narrow: narrow, termOf: termOf, altsOf: altsOf,
    clauseGroups: clauseGroups, buildPlan: buildPlan, fixLatin: fixLatin, knownWord: knownWord };
})();
