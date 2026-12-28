/* 회원 화면의 자료 접점 — 회사·제품·시그널을 부르는 곳은 이 파일 하나다.
   화면(member-company.js)은 GRM_MEMBER_DATA 의 함수만 부르고, 어디서 오는 자료인지 모른다.
   저장 표가 확정되면 GRM_MEMBER_SOURCE 를 채우는 파일(지금은 member-company-sample.js)만 바꾼다.

   GRM_MEMBER_SOURCE 가 갖출 것 — 모두 Promise 를 돌려주고, 실패는 reject 한다.
     onSession(cb)                cb(null | {id, email}) — 로그인 상태가 바뀔 때마다
     searchCompanies(q)           [{id, name, name_en, former[], entps:[{no, name}], total, active, reps[]}]
     getRegistration()            null | {company, registered_at}
     saveRegistration(companyId)  {company, registered_at}
     removeRegistration()
     listProducts(company)        {total, as_of, rows:[허가 줄]}   total 은 식약처가 밝힌 전체 수
     getProduct(seq)              허가 줄 + 상세 칸 + doc_links {ee, ud, nb, ii}
     listSignals(company)         {sources:[{name, name_en, ok_at|null}], items:[시그널]}
     getAnswers()                 {"시그널|품목코드": {질문: 값}}
     saveAnswers(signalId, seqs, question, value)
     getReports() / saveReport(signalId, seq, reason)   reason 이 "" 면 취소
     getNotes() / saveNote(signalId, {status, memo, at})   status 는 open·doing·done·not_applicable
     getAlerts()                  {enabled, lang, last_ok, lost_since, lost_count, reason, lost:[{day, items:[{signal, kind, title, title_en}]}]}
     saveAlerts(on, "ko"|"en")    {enabled, reason}   수신 거부한 주소면 reject 하고 오류에 blocked: true
     reason 은 bounce(반송)·unsubscribed(수신 거부)·null, kind 는 late·due7·due30·due90·check·new.
   removeRegistration 은 답·알림·처리 기록까지 함께 지운다. saveRegistration(회사 바꾸기)은 지우지 않는다.
   시그널: {id, kind, src, title, summary, published, url, match, asks[], ref, due, due_label, stages[{key, due|null, due_text, track, label}], steps[], refs[]} (글 칸은 _en 짝)
     ref 는 다른 회사 사례라는 뜻이고 판정을 내지 않는다.
     stages 의 due 가 null 이면 공고에 날짜가 없는 단계다. 갈래 질문(options 에 track)이 있으면 회원이 고르기 전에는 갈래마다 첫 기한이 같을 때만 그 날짜를 보인다.
     품목별 답 track·submitted_<단계 key>("yes"|"preparing", 준비 중은 기한을 바꾸지 않는다)·due_result(YYYY-MM-DD)·exclusion("requested")은 기한에만 쓴다.
   저장: 답과 알림은 member_answer_set/remove(질문 이름은 소문자·숫자·밑줄, 알림은 'mismatch'), 처리 기록은 member_note_set.
   회사는 한 회사가 가진 업체번호를 모두 묶은 단위다(번호가 둘이면 entps 도 둘, 제품은 둘을 합친다).
   허가 줄의 칸 이름은 저장 표 mfds_permit_item 과 같다.
     목록: item_seq item_name item_eng_name entp_name entp_no cancel_name cancel_date item_permit_date change_date
           etc_otc make_material_flag permit_kind main_ingr_raw main_ingr_eng ingr_raw
     상세: 위 칸 + material_raw chart storage_method valid_term pack_unit cnsgn_manuf change_history_raw
     doc_links.ii(첨부문서)는 열리는 것을 확인한 제품에만 넣는다. 식약처 칸에 주소가 있어도 404 인 제품이 있다.
   회원이 넣은 답과 알림은 계정마다 따로 저장한다. 주소창·통계·오류 기록에 이름을 남기지 않는다. */
(function (root) {
  "use strict";
  var TIMEOUT_MS = 30000;
  var STALE_MS = 36 * 3600 * 1000;   // 허가 자료는 하루 한 번 받는다 — 예약이 늦는 날을 멈춤으로 보지 않게 여유를 둔다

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
    // 변경 이름 안에도 빗금이 있을 수 있어 날짜 뒤의 빗금에서만 나눈다(뒤돌아보기는 옛 사파리에서 파일 전체를 멈춘다).
    return clean(s).replace(/(\d{4}-\d{2}-\d{2})\//g, "$1\n").split("\n").map(function (x) {
      var m = /^(.*),\s*(\d{4}-\d{2}-\d{2})$/.exec(x);
      return m ? { what: clean(m[1]), date: m[2] } : null;
    }).filter(Boolean);
  }
  function status(name) {
    var n = clean(name);
    if (n === "정상") return "active";
    if (n === "유효기간만료") return "expired";
    if (/취하|취소|폐업/.test(n)) return "withdrawn";
    return "unknown";   // 모르는 말은 정상으로 보지 않고 원문 그대로 보인다
  }

  function product(r) {
    var ex = parseIngr(r.ingr_raw);
    return {
      seq: clean(r.item_seq), name: clean(r.item_name), name_en: clean(r.item_eng_name),
      entp_no: clean(r.entp_no), entp: clean(r.entp_name),
      actives: parseIngr(r.main_ingr_raw),
      actives_en: clean(r.main_ingr_eng).split("/").map(clean).filter(Boolean),
      excipients: ex, excipients_known: ex.length > 0,
      status: status(r.cancel_name), status_raw: clean(r.cancel_name), ended: ymd(r.cancel_date),
      otc: clean(r.etc_otc), form: clean(r.make_material_flag), permit_kind: clean(r.permit_kind),
      // 수출용은 따로 온 칸이 없고 제품명 안의 표기로만 안다.
      exported: /수출용/.test(clean(r.item_name)),
      permit_date: ymd(r.item_permit_date), change_date: ymd(r.change_date)
    };
  }
  function detail(r) {
    var p = product(r);
    p.materials = parseMaterial(r.material_raw);
    p.chart = clean(r.chart); p.storage = clean(r.storage_method); p.valid_term = clean(r.valid_term);
    p.pack = clean(r.pack_unit); p.contract = clean(r.cnsgn_manuf);
    p.history = parseHistory(r.change_history_raw);
    // 원문은 식약처 PDF 로만 잇는다. 다른 주소가 섞여 오면 버린다.
    p.docs = {};
    ["ee", "ud", "nb", "ii"].forEach(function (k) {
      var u = clean((r.doc_links || {})[k]);
      if (/^https:\/\/nedrug\.mfds\.go\.kr\//.test(u)) p.docs[k] = u;
    });
    p.url = /^\d+$/.test(p.seq) ? "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=" + p.seq : "";
    return p;
  }

  // ── 판정 — 해당(yes) / 확인 필요(ask) / 해당 아님(no) / 다른 회사 사례(ref). 걸리는 데가 없으면 null.
  // 허가 표기만으로는 '해당'도 '해당 아님'도 내지 않는다. 둘은 품목기준코드가 같거나 회원이 답했을 때만 나온다.
  // 시그널의 match: seqs(품목기준코드), check_seqs(제품명·업체명으로 맞춘 품목 — 회원이 대상인지 고른다), actives·excipients(이름 완전 일치), codes(성분 코드),
  //   families [{stems, ask}] — 이름 앞부분이 같고 뒤가 등급 표기뿐인 것. 그 등급이 ask 질문의 허가 표기 값이 된다.
  function graded(name, fam) {
    var k = ingrKey(name).replace(/[()\[\]]/g, ""), best = "";
    fam.stems.forEach(function (s) { s = ingrKey(s); if (k.indexOf(s) === 0 && s.length > best.length) best = s; });
    if (!best) return null;
    var rest = k.slice(best.length);
    return /^(타입|type)?[0-9a-z]*$/.test(rest) ? { grade: rest } : null;
  }
  function judge(sig, p, ans) {
    var m = sig.match || {}, hits = [], field = "";
    if ((m.seqs || []).indexOf(p.seq) >= 0) return { seq: p.seq, status: "yes", field: "product", text: p.name, own: !sig.stages, asks: [], given: [] };
    if ((m.check_seqs || []).indexOf(p.seq) >= 0) { hits.push({ name: p.name, known: {} }); field = "name"; }
    [["active", p.actives, m.actives], ["excipient", p.excipients, m.excipients]].forEach(function (x) {
      var names = (x[2] || []).map(ingrKey), fams = x[0] === "excipient" ? m.families || [] : [];
      if (!x[2] && !fams.length) return;
      x[1].forEach(function (i) {
        var known = {}, on = names.indexOf(ingrKey(i.name)) >= 0 || i.codes.some(function (c) { return (m.codes || []).indexOf(c) >= 0; });
        fams.forEach(function (f) { var g = graded(i.name, f); if (g) { on = true; known[f.ask] = g.grade; } });
        if (on) { hits.push({ name: i.name, known: known }); field = field || x[0]; }
      });
    });
    if (!hits.length) {
      // 첨가제 칸이 빈 제품은 안 쓰는 것이 아니라 모르는 것이다.
      return (m.excipients || m.families) && !p.excipients_known
        ? { seq: p.seq, status: "ask", field: "blank", text: "", asks: [], given: [] } : null;
    }
    var out = { seq: p.seq, field: field, text: hits.map(function (h) { return h.name; }).join(", "), names: hits.map(function (h) { return h.name; }), asks: [], given: [] };
    if (sig.ref) { out.status = "ref"; return out; }
    var no = false, open = null, soft = null, track = trackAsk(sig);   // soft = 고른 답이 해당도 해당 아님도 가르지 않음(hit 없음)
    (sig.asks || []).forEach(function (q) {
      if (q === track) return;
      var find = function (v) { return v ? q.options.filter(function (x) { return x.v.toLowerCase() === String(v).toLowerCase(); })[0] : null; };
      var marked = hits.map(function (h) { return find(h.known[q.id]); }), bad = marked.filter(function (o) { return o && o.hit; })[0];
      marked.forEach(function (o) { if (o && !out.given.some(function (g) { return g.o === o; })) out.given.push({ q: q, o: o }); });
      if (bad) return;   // 걸린 성분이 여럿이면 하나라도 대상 표기일 때 다음 질문으로 간다
      var o = find((ans || {})[q.id]);
      out.asks.push({ id: q.id, label: q.label, label_en: q.label_en, options: q.options, value: o ? o.v : "", marked: marked.some(Boolean) });
      if (o && o.hit === false) no = true;
      if (o && o.hit == null) soft = o;
      if (!o && !open) open = q;
    });
    out.status = no ? "no" : open || soft || !out.asks.length ? "ask" : "yes";   // 물을 것이 없는 이름 일치는 해당으로 올리지 않는다
    if (out.status === "ask") { var by = open ? soft || open : {}; out.need = by.need; out.need_en = by.need_en; }
    return out;
  }
  function kstToday() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }
  // 갈래(시험 종류·제출 자료)를 묻는 질문은 기한만 정하고 판정에는 쓰지 않는다.
  function trackAsk(sig) { return (sig.asks || []).filter(function (q) { return q.options.some(function (o) { return o.track; }); })[0]; }
  // 한 품목의 기한 상태 — 메일이 쓰는 mfds_reeval.item_deadline_state 와 같은 규칙이다. 두 쪽을 한 시험 자료로 견준다.
  //   대상인지 답하기 전, 갈래를 고르기 전에는 모든 갈래의 첫 기한이 같을 때만 그 날짜를 준다(491·494·526). 다르면(164·527) 고르지 않는다. 제출함은 단계마다다 — 계획서를 내도 결과보고서 기한은 남는다.
  //   날짜 없는 단계만 회원이 적은 날로 채운다. 당일은 남은 날이다.
  function filled(list, ans) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(ans.due_result || "")) return list;
    return list.map(function (x) {
      if (x.due) return x;
      var c = {}; Object.keys(x).forEach(function (k) { c[k] = x[k]; }); c.due = ans.due_result; c.typed = true; return c;
    });
  }
  function commonFirst(sig) {
    if (!sig.stages || !sig.stages.length) return sig.due || null;
    var first = {}, all = {};
    sig.stages.forEach(function (x) { var k = x.track || ""; all[k] = 1; if (x.due && (!first[k] || x.due < first[k])) first[k] = x.due; });
    var days = Object.keys(all).map(function (k) { return first[k] || ""; });
    return days[0] && days.every(function (d) { return d === days[0]; }) ? days[0] : null;
  }
  function deadline(sig, ans, today) {
    ans = ans || {};
    if ((sig.asks || []).some(function (q) { return q.id === "target"; }) && ans.target !== "yes") {
      return ans.target === "no" ? { state: "not_target", due: null, stages: [], all: [] } : { state: "confirm_target", due: commonFirst(sig), stages: [], all: [] };
    }
    var list = sig.stages && sig.stages.length ? sig.stages : [{ key: "due", due: sig.due || null, label: sig.due_label, label_en: sig.due_label_en }];
    if (list.some(function (x) { return x.track; })) {
      var mine = list.filter(function (x) { return ans.track && x.track === ans.track; });
      if (!mine.length) return { state: "choose_track", due: commonFirst(sig), stages: list, all: [] };
      list = mine;
    }
    list = filled(list, ans);
    var left = list.filter(function (x) { return ans["submitted_" + x.key] !== "yes"; });
    if (!left.length) return { state: "submitted", due: null, stages: list, all: list };
    var ahead = left.map(function (x) { return x.due; }).filter(function (d) { return d && d >= today; }).sort();
    var r = { state: ahead.length ? "open" : left.some(function (x) { return !x.due; }) ? "waiting_notice" : "overdue", due: ahead[0] || null, stages: left, all: list };
    // 지났는데 내지 않은 단계는 다음 기한이 있어도 남긴다. 제외 신청은 결과 전이라 기한을 바꾸지 않는다.
    r.missed = left.filter(function (x) { return x.due && x.due < today; }).map(function (x) { return x.key; });
    if (ans.exclusion === "requested") r.exclusion = "requested";
    return r;
  }

  var RANK = { ask: 0, yes: 1, ref: 2, no: 3 };
  function ended(p) { return p.status === "expired" || p.status === "withdrawn"; }
  function signalView(sig, products, answers, reports, note) {
    var hits = [], old = [], blank = [];
    products.forEach(function (p) {
      var key = sig.id + "|" + p.seq;
      var h = judge(sig, p, answers[key]);
      if (!h) return;
      if (h.field === "blank") { if (p.status === "active") blank.push(p.seq); return; }
      h.product = p; h.reported = reports[key] || "";
      // 기한은 정상 제품에만 둔다. 대상인지 답하기 전(ask)에도 날짜를 정할 수 있으면 함께 둔다.
      if (sig.stages && (h.status === "yes" || h.status === "ask") && !ended(p)) {
        var a = answers[key] || {}, q = trackAsk(sig);
        h.deadline = deadline(sig, a, kstToday()); h.typed = a.due_result || ""; h.excluded = a.exclusion === "requested";
        h.steps = h.deadline.all.map(function (x) { var v = a["submitted_" + x.key] || ""; return { stage: x, value: v, sent: v === "yes" }; });
        if (q && h.status === "yes") h.track = { id: q.id, label: q.label, label_en: q.label_en, need: q.need, need_en: q.need_en, options: q.options, value: h.deadline.state === "choose_track" ? "" : a.track || "" };
      }
      (ended(p) ? old : hits).push(h);
    });
    var byRank = function (a, b) { return RANK[a.status] - RANK[b.status] || a.product.name.localeCompare(b.product.name, "ko"); };
    hits.sort(byRank); old.sort(byRank);
    var live = hits.filter(function (h) { return !h.reported; });
    var n = { yes: 0, ask: 0, no: 0, ref: 0 };
    live.forEach(function (h) { n[h.status]++; });
    var v = {};
    Object.keys(sig).forEach(function (k) { v[k] = sig[k]; });
    v.note = note || {}; v.blank = blank; v.hits = hits; v.ended = old; v.count = n;
    v.own = live.concat(old).some(function (h) { return h.own; });
    v.due = sig.due || "";
    if (sig.stages) {
      var on = live.filter(function (h) { return h.deadline; }), of = function (s) { return on.filter(function (h) { return h.deadline.state === s; }); };
      v.choose = of("choose_track").length; v.late = on.filter(function (h) { return (h.deadline.missed || []).length; }).length; v.waiting = of("waiting_notice").length;
      // 고르기 전의 날짜가 이미 지났으면 '지남'으로 단정하지 않는다 — 대표 기한에서 뺀다.
      var dated = on.filter(function (h) { return h.deadline.due && h.deadline.due >= kstToday(); });
      v.due = dated.map(function (h) { return h.deadline.due; }).sort()[0] || "";
      v.due_items = dated.filter(function (h) { return h.deadline.due === v.due; }).length;
    }
    return v;
  }

  function guard(p) {
    var t;
    return Promise.race([
      Promise.resolve().then(p),
      new Promise(function (_, no) { t = setTimeout(function () { no(new Error("timeout")); }, TIMEOUT_MS); })
    ]).then(function (v) { clearTimeout(t); return v; }, function (e) { clearTimeout(t); throw e; });
  }

  var cache = {}, bell = null;   // bell = 알림 메일 상태
  var api = {
    onSession: function (cb) {
      var s = root.GRM_MEMBER_SOURCE;
      if (!s) { cb(null); return; }
      s.onSession(function (u) { cache = {}; bell = null; cb(u); });
    },
    searchCompanies: function (q) {
      if (companyKey(q).length < 2) return Promise.resolve([]);
      return guard(function () { return root.GRM_MEMBER_SOURCE.searchCompanies(q); });
    },
    registration: function () { return guard(function () { return root.GRM_MEMBER_SOURCE.getRegistration(); }); },
    register: function (id) { cache = {}; return guard(function () { return root.GRM_MEMBER_SOURCE.saveRegistration(id); }); },
    unregister: function () { cache = {}; bell = null; return guard(function () { return root.GRM_MEMBER_SOURCE.removeRegistration(); }); },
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
        // ok_at 이 null 이면 날마다 받는 자료가 아니라 공고에서 옮긴 것이다. 멈춤으로도, 확인한 시각으로도 치지 않는다.
        var timed = state.sources.filter(function (s) { return s.ok_at !== null; });
        timed.forEach(function (s) { s.stale = !(Date.now() - Date.parse(s.ok_at || "") < STALE_MS); });
        state.stale = !timed.length || timed.some(function (s) { return s.stale; });
        // 화면의 확인 시각은 가장 최근 것이 아니라 가장 오래된 것이다.
        state.checked = timed.map(function (s) { return s.ok_at || ""; }).sort()[0] || "";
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
    alerts: function () {
      if (!bell) { var p = bell = guard(function () { return root.GRM_MEMBER_SOURCE.getAlerts(); }).then(function (r) {
        if (!r || typeof r.enabled !== "boolean") throw new Error("member: alerts");
        return r;
      }); p.catch(function () { if (bell === p) bell = null; }); }
      return bell;
    },
    // 서버가 돌려준 켬·끔이 고른 것과 같을 때만 저장된 것으로 친다.
    setAlerts: function (on, lang) {
      return guard(function () { return root.GRM_MEMBER_SOURCE.saveAlerts(on, lang); }).then(function (r) {
        bell = null;
        if (!r || r.enabled !== on) throw new Error("member: alerts");
        return api.alerts().catch(function () { return { enabled: on, reason: r.reason || null, lost: [] }; });
      }, function (e) { bell = null; throw e; });
    },
    clear: function () { cache = {}; bell = null; }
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

  api.ended = ended;
  root.GRM_MEMBER_DATA = api;
  root.GRM_MEMBER_PURE = { companyKey: companyKey, ingrKey: ingrKey, product: product, detail: detail, judge: judge,
    signalView: signalView, deadline: deadline, ended: ended, parseMaterial: parseMaterial, parseHistory: parseHistory, status: status };
})(typeof window === "undefined" ? globalThis : window);
