/* 회원 화면의 자료 접점 — 회사·제품·시그널을 부르는 곳은 이 파일 하나다.
   화면(member-company.js)은 GRM_MEMBER_DATA 의 함수만 부르고, 어디서 오는 자료인지 모른다.
   저장 표가 확정되면 GRM_MEMBER_SOURCE 를 채우는 파일(지금은 member-company-sample.js)만 바꾼다.

   GRM_MEMBER_SOURCE 가 갖출 것 — 모두 Promise 를 돌려주고, 실패는 reject 한다.
     onSession(cb)                cb(null | {id}) — 로그인 상태가 바뀔 때마다
     searchCompanies(q)           [{id, name, name_en, former[], entps:[{no, name}], total, active, reps[]}]
     getRegistration()            null | {company, registered_at}
     saveRegistration(companyId)  {company, registered_at}
     removeRegistration()
     listProducts(company)        {total, as_of, rows:[식약처 허가정보 줄]}   total 은 식약처가 밝힌 전체 수
     getProduct(seq)              식약처 상세 줄
     listSignals(company)         {sources:[{name, name_en, ok_at}], items:[시그널]}
     getAnswers()                 {"시그널|품목코드": {질문: 값}}
     saveAnswers(signalId, seqs, question, value)
     getReports() / saveReport(signalId, seq, reason)   reason 이 "" 면 취소
     getNotes() / saveNote(signalId, {status, memo, at})   status 는 ""·doing·done·na
   removeRegistration 은 답·알림·처리 기록까지 함께 지운다. saveRegistration(회사 바꾸기)은 지우지 않는다.
   회사는 한 회사가 가진 업체번호를 모두 묶은 단위다(번호가 둘이면 entps 도 둘, 제품은 둘을 합친다).
   회원이 넣은 답과 알림은 계정마다 따로 저장한다. 주소창·통계·오류 기록에 이름을 남기지 않는다. */
(function (root) {
  "use strict";
  var TIMEOUT_MS = 30000;
  var STALE_MS = 24 * 3600 * 1000;

  function clean(s) { return String(s == null ? "" : s).replace(/[\s\u3000]+/g, " ").trim(); }

  // 회사 이름 비교 — 법인꼴·띄어쓰기·기호·대소문자를 뗀다.
  function companyKey(s) {
    return clean(s).normalize("NFKC").toLowerCase()
      .replace(/\(주\)|\(유\)|주식회사|유한책임회사|유한회사/g, "")
      .replace(/\b(co|company|ltd|limited|inc|incorporated|corp|corporation|llc)\b\.?/g, "")
      .replace(/[^0-9a-z가-힣]/g, "");
  }
  // 성분 이름 비교 — 글자 포함이 아니라 완전 일치로만 쓴다(이름이 더 긴 다른 성분이 섞이지 않게).
  function ingrKey(s) { return clean(s).normalize("NFKC").toLowerCase().replace(/[\s·\-]/g, ""); }

  function ymd(s) {
    var m = /^(\d{4})-?(\d{2})-?(\d{2})/.exec(clean(s));
    return m ? m[1] + "-" + m[2] + "-" + m[3] : "";
  }
  // "[M007131]정제수|[M040043]글리세린" → [{code, name}]. 같은 이름은 코드가 달라도 한 번만 보인다.
  function parseIngr(s) {
    var seen = {}, out = [];
    clean(s).split("|").forEach(function (part) {
      var m = /^\s*(?:\[([^\]]*)\])?\s*(.+)$/.exec(part);
      if (!m) return;
      var name = clean(m[2]), k = ingrKey(name);
      if (!k) return;
      if (seen[k]) { if (m[1] && seen[k].codes.indexOf(m[1]) < 0) seen[k].codes.push(m[1]); return; }
      seen[k] = { name: name, codes: m[1] ? [m[1]] : [] };
      out.push(seen[k]);
    });
    return out;
  }
  // "총량 : …|성분명 : …|분량 : …|단위 : …|규격 : …;총량 : …" → 주성분 줄
  function parseMaterial(s) {
    return clean(s).split(";").map(function (row) {
      var o = {};
      row.split("|").forEach(function (kv) {
        var i = kv.indexOf(":");
        if (i > 0) o[clean(kv.slice(0, i))] = clean(kv.slice(i + 1));
      });
      return { name: o["성분명"] || "", amount: clean((o["분량"] || "") + (o["단위"] || "")),
        per: (o["총량"] || "").replace(/\s*중$/, ""), spec: o["규격"] || "" };
    }).filter(function (m) { return m.name; });
  }
  function parseHistory(s) {
    // 변경 이름 안에도 빗금이 있을 수 있어 날짜 뒤의 빗금에서만 나눈다.
    return clean(s).split(/(?<=\d{4}-\d{2}-\d{2})\//).map(function (x) {
      var m = /^(.*),\s*(\d{4}-\d{2}-\d{2})$/.exec(x);
      return m ? { what: clean(m[1]), date: m[2] } : null;
    }).filter(Boolean);
  }
  // 효능·용법·주의사항 문서 → 글자만. 식약처 글을 화면에 HTML 로 넣지 않는다.
  function parseDoc(xml) {
    if (!clean(xml) || typeof root.DOMParser !== "function") return [];
    var d = new root.DOMParser().parseFromString(String(xml), "text/xml"), out = [];
    if (d.getElementsByTagName("parsererror").length) return [];
    Array.prototype.forEach.call(d.getElementsByTagName("ARTICLE"), function (a) {
      var t = clean(a.getAttribute("title"));
      if (t) out.push({ head: true, text: t });
      Array.prototype.forEach.call(a.getElementsByTagName("PARAGRAPH"), function (p) {
        var plain = new root.DOMParser().parseFromString(p.textContent || "", "text/html").body.textContent;
        if (clean(plain)) out.push({ head: false, text: clean(plain) });
      });
    });
    return out;
  }

  function status(name) {
    var n = clean(name);
    if (n === "정상") return "active";
    if (n === "유효기간만료") return "expired";
    if (/취하|취소|폐업/.test(n)) return "withdrawn";
    return "unknown";   // 모르는 말은 정상으로 보지 않고 원문 그대로 보인다
  }

  function product(r) {
    var ex = parseIngr(r.INGR_NAME);
    return {
      seq: clean(r.ITEM_SEQ), name: clean(r.ITEM_NAME), name_en: clean(r.ITEM_ENG_NAME),
      entp_no: clean(r.ENTP_NO), entp: clean(r.ENTP_NAME),
      actives: parseIngr(r.MAIN_ITEM_INGR || r.ITEM_INGR_NAME),
      actives_en: clean(r.MAIN_INGR_ENG).split("/").map(clean).filter(Boolean),
      excipients: ex, excipients_known: ex.length > 0,
      status: status(r.CANCEL_NAME), status_raw: clean(r.CANCEL_NAME), ended: ymd(r.CANCEL_DATE),
      otc: clean(r.ETC_OTC_CODE || r.SPCLTY_PBLC), reexam_end: reexamEnd(r.REEXAM_DATE)
    };
  }
  function reexamEnd(s) {
    var all = clean(s).match(/\d{4}-?\d{2}-?\d{2}/g);
    return all ? ymd(all[all.length - 1]) : "";
  }
  function detail(r) {
    var p = product(r);
    p.materials = parseMaterial(r.MATERIAL_NAME);
    p.permit_date = ymd(r.ITEM_PERMIT_DATE);
    p.change_date = ymd(r.CHANGE_DATE);
    p.permit_kind = clean(r.PERMIT_KIND_NAME);
    p.chart = clean(r.CHART); p.storage = clean(r.STORAGE_METHOD); p.valid_term = clean(r.VALID_TERM);
    p.pack = clean(r.PACK_UNIT); p.contract = clean(r.CNSGN_MANUF); p.atc = clean(r.ATC_CODE);
    p.history = parseHistory(r.GBN_NAME);
    p.docs = { effect: parseDoc(r.EE_DOC_DATA), dose: parseDoc(r.UD_DOC_DATA), caution: parseDoc(r.NB_DOC_DATA) };
    p.url = /^\d+$/.test(p.seq) ? "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=" + p.seq : "";
    return p;
  }

  // ── 판정 — 해당(yes) / 확인 필요(ask) / 해당 아님(no). 걸리는 데가 없으면 null.
  // 모르는 것이 하나라도 남으면 '해당'도 '해당 아님'도 아니라 '확인 필요'다.
  function judge(sig, p, ans) {
    var m = sig.match || {}, hit = null, field = "";
    if ((m.seqs || []).indexOf(p.seq) >= 0) return { seq: p.seq, status: "yes", field: "product", text: p.name, own: true, asks: [], given: [] };
    if (m.reexam) return p.reexam_end ? { seq: p.seq, status: "yes", field: "reexam", text: p.reexam_end, date: p.reexam_end, asks: [], given: [] } : null;
    [["active", p.actives, m.actives], ["excipient", p.excipients, m.excipients]].forEach(function (x) {
      if (hit || !x[2]) return;
      var names = x[2].map(function (n) { return ingrKey(n.name || n); });
      x[1].forEach(function (i) {
        if (hit) return;
        var at = names.indexOf(ingrKey(i.name));
        if (at < 0 && !i.codes.some(function (c) { return (m.codes || []).indexOf(c) >= 0; })) return;
        hit = i; field = x[0]; hit = { name: i.name, known: (at >= 0 && x[2][at].known) || {} };
      });
    });
    if (!hit) {
      // 첨가제 칸이 빈 제품은 안 쓰는 것이 아니라 모르는 것이다.
      return m.excipients && !p.excipients_known
        ? { seq: p.seq, status: "ask", field: "blank", text: "", asks: [], given: [] } : null;
    }
    var asks = [], no = null, given = [];
    (sig.asks || []).forEach(function (q) {
      var known = hit.known[q.id], v = known || (ans || {})[q.id] || "";
      var o = q.options.filter(function (x) { return x.v === v; })[0];
      if (!known) asks.push({ id: q.id, label: q.label, label_en: q.label_en, options: q.options, value: o ? v : "" });
      if (o) given.push({ q: q, o: o, mine: !known });
      if (o && o.hit === false && !no) no = o;
    });
    var open = asks.some(function (a) { return !a.value; });
    return { seq: p.seq, status: no ? "no" : open ? "ask" : "yes", field: field, text: hit.name, asks: asks, given: given };
  }

  var RANK = { ask: 0, yes: 1, no: 2 };
  function signalView(sig, products, answers, reports, note) {
    var hits = [], ended = [], blank = [];
    products.forEach(function (p) {
      var key = sig.id + "|" + p.seq;
      var h = judge(sig, p, answers[key]);
      if (!h) return;
      if (h.field === "blank") { if (p.status === "active") blank.push(p.seq); return; }
      h.product = p; h.reported = reports[key] || "";
      (p.status === "active" ? hits : ended).push(h);
    });
    var byRank = function (a, b) { return RANK[a.status] - RANK[b.status] || a.product.name.localeCompare(b.product.name, "ko"); };
    hits.sort(byRank); ended.sort(byRank);
    var live = hits.filter(function (h) { return !h.reported; });
    var n = { yes: 0, ask: 0, no: 0 };
    live.forEach(function (h) { n[h.status]++; });
    var v = {};
    Object.keys(sig).forEach(function (k) { v[k] = sig[k]; });
    v.note = note || {}; v.blank = blank; v.hits = hits; v.ended = ended; v.count = n;
    v.own = live.concat(ended).some(function (h) { return h.own; });
    v.due = sig.due || (sig.match && sig.match.reexam
      ? live.map(function (h) { return h.date; }).filter(Boolean).sort()[0] || "" : "");
    return v;
  }

  function guard(p) {
    var t;
    return Promise.race([
      Promise.resolve().then(p),
      new Promise(function (_, no) { t = setTimeout(function () { no(new Error("timeout")); }, TIMEOUT_MS); })
    ]).then(function (v) { clearTimeout(t); return v; }, function (e) { clearTimeout(t); throw e; });
  }

  var cache = {};
  var api = {
    onSession: function (cb) {
      var s = root.GRM_MEMBER_SOURCE;
      if (!s) { cb(null); return; }
      s.onSession(function (u) { cache = {}; cb(u); });
    },
    searchCompanies: function (q) {
      if (companyKey(q).length < 2) return Promise.resolve([]);
      return guard(function () { return root.GRM_MEMBER_SOURCE.searchCompanies(q); });
    },
    registration: function () { return guard(function () { return root.GRM_MEMBER_SOURCE.getRegistration(); }); },
    register: function (id) { cache = {}; return guard(function () { return root.GRM_MEMBER_SOURCE.saveRegistration(id); }); },
    unregister: function () { cache = {}; return guard(function () { return root.GRM_MEMBER_SOURCE.removeRegistration(); }); },
    // 제품과 시그널을 한 번에 — 화면마다 다른 숫자가 나오지 않게 모든 개수는 이 결과에서 센다.
    load: function (company) {
      if (cache.id === company.id) return cache.p;
      var S = root.GRM_MEMBER_SOURCE;
      var p = guard(function () {
        return Promise.all([S.listProducts(company), S.listSignals(company), S.getAnswers(), S.getReports(), S.getNotes()]);
      }).then(function (r) {
        var seen = {}, products = (r[0].rows || []).map(product).filter(function (x) {
          if (!x.seq || seen[x.seq]) return false;
          seen[x.seq] = 1; return true;
        });
        var state = { products: products, total: r[0].total, as_of: r[0].as_of, sources: r[1].sources || [],
          raw: r[1].items || [], answers: r[2] || {}, reports: r[3] || {}, notes: r[4] || {} };
        state.sources.forEach(function (s) { s.stale = !(Date.now() - Date.parse(s.ok_at || "") < STALE_MS); });
        state.stale = !state.sources.length || state.sources.some(function (s) { return s.stale; });
        // 화면의 확인 시각은 가장 최근 것이 아니라 가장 오래된 것이다.
        state.checked = state.sources.map(function (s) { return s.ok_at || ""; }).sort()[0] || "";
        recount(state);
        return state;
      });
      cache = { id: company.id, p: p };
      p.catch(function () { if (cache.p === p) cache = {}; });
      return p;
    },
    product: function (seq) { return guard(function () { return root.GRM_MEMBER_SOURCE.getProduct(seq); }).then(function (r) { return r ? detail(r) : null; }); },
    answer: function (state, sid, seqs, q, v) {
      return guard(function () { return root.GRM_MEMBER_SOURCE.saveAnswers(sid, seqs, q, v); }).then(function () {
        seqs.forEach(function (s) { var k = sid + "|" + s; (state.answers[k] = state.answers[k] || {})[q] = v; });
        recount(state);
      });
    },
    report: function (state, sid, seq, reason) {
      return guard(function () { return root.GRM_MEMBER_SOURCE.saveReport(sid, seq, reason); }).then(function () {
        state.reports[sid + "|" + seq] = reason; recount(state);
      });
    },
    note: function (state, sid, note) {
      return guard(function () { return root.GRM_MEMBER_SOURCE.saveNote(sid, note); }).then(function () { state.notes[sid] = note; recount(state); });
    },
    clear: function () { cache = {}; }
  };
  function recount(state) {
    var order = state.order;   // 답을 고르는 동안 줄이 자리를 바꾸지 않게 처음 순서를 지킨다
    state.signals = state.raw.map(function (s) { return signalView(s, state.products, state.answers, state.reports, state.notes[s.id]); })
      .filter(function (s) { return s.hits.length || s.ended.length; });
    if (order) state.signals.forEach(function (s) {
      var o = order[s.id] || [];
      s.hits.sort(function (a, b) { return o.indexOf(a.seq) - o.indexOf(b.seq); });
    });
    else {
      state.order = {};
      state.signals.forEach(function (s) { state.order[s.id] = s.hits.map(function (h) { return h.seq; }); });
    }
    state.blank = state.products.filter(function (p) { return p.status === "active" && !p.excipients_known; }).length;
    state.bySeq = {};
    state.signals.forEach(function (s) {
      s.hits.concat(s.ended).forEach(function (h) { (state.bySeq[h.seq] = state.bySeq[h.seq] || []).push({ sig: s, hit: h }); });
    });
  }

  root.GRM_MEMBER_DATA = api;
  root.GRM_MEMBER_PURE = { companyKey: companyKey, ingrKey: ingrKey, product: product, detail: detail, judge: judge,
    signalView: signalView, parseMaterial: parseMaterial, parseHistory: parseHistory, status: status };
})(typeof window === "undefined" ? globalThis : window);
