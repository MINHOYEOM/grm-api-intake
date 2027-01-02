/* 회원 화면의 실제 자료 — GRM_MEMBER_SOURCE 의 계약은 member-company-data.js 머리에 있다.
   저장 표 221(회원)·222(허가)·224·227(시그널, 회사 찾기)의 함수만 부른다. 표를 주소로 직접 부르지 않는다.
   모두 rpc 의 본문(POST)으로 보낸다 — 회사·제품·원료 이름이 주소나 접속 기록에 남지 않게 { get: true } 를 쓰지 않는다.
   알림 메일은 member_alert_status·member_alert_set 두 함수다. 켤 때만 newsletter-optin 의 읽기 전용 조회를 먼저 부른다.
   해외 허가 제품은 249 의 함수로 읽는다. 249 를 운영에 적용한 뒤에 이 화면을 내보낸다(없는 함수를 부르면 브라우저가 콘솔에 404 를 남긴다).
   허가 제품이 없는 제조사의 제조소(247)는 member_firm_search 의 줄에 certs 가 있을 때만 부른다(extras).
   오류에는 함수 이름만 담는다. 서버가 돌려준 글에는 회원이 넣은 값이 섞일 수 있다. */
(function (root) {
  "use strict";
  var PAGE = 500, PAGES = 40;
  var cfg = root.document && root.document.getElementById("grm-reactions-cfg");
  var url = cfg && cfg.getAttribute("data-url"), key = cfg && cfg.getAttribute("data-key"), sb = null;
  try {
    // 로그인은 reactions.js 와 같은 저장 칸을 쓴다. 로그인·로그아웃 화면도 그쪽 것이다.
    if (url && key && root.supabase) sb = root.supabase.createClient(url, key, { auth: { storageKey: "grm-public-auth-v1", persistSession: true, autoRefreshToken: true, detectSessionInUrl: false } });
  } catch (e) { sb = null; }

  function call(fn, args) {
    if (!sb) return Promise.reject(new Error("member: off"));
    return Promise.resolve(sb.rpc(fn, args || {})).then(function (r) {
      if (!r || r.error) throw new Error("member: " + fn);
      return r.data;
    });
  }
  // 나눠 받기 — page(offset) 를 total 까지(많아야 PAGES 번). 빈 쪽이 오면 멈춘다(덜 받은 것은 rows.length < total 로 드러난다)
  function paged(page) {
    return page(0).then(function (first) {
      first = first || {};
      var rows = first.items || [], next = function (n) {
        if (rows.length >= (first.total || 0) || n >= PAGES) return null;
        return page(n * PAGE).then(function (r) {
          if (!r || !r.items || !r.items.length) return null;
          rows = rows.concat(r.items); return next(n + 1);
        });
      };
      return Promise.resolve(next(1)).then(function () { return { first: first, rows: rows }; });
    });
  }
  // ── 해외 허가 제품(249) ──
  // 해외 회사의 열쇠는 "US:<holder_key>" 꼴이다. 국내 업체 키에는 쌍점이 없다.
  function abroad(id) { var m = /^(US|EU):([\s\S]+)$/.exec(id || ""); return m ? { country: m[1], holder: m[2] } : null; }
  function overseas(x) {
    return { id: x.country + ":" + x.holder_key, country: x.country, name: x.name, name_en: x.name, former: [], permits: false, total: 0, active: 0, recalls: 0, actions: 0, certs: 0, cert_kinds: [], consigned: null,
      n_permits: x.n_permits || 0, n_other: x.n_other || 0, n_unmarked: x.n_unmarked || 0, n_discontinued: x.n_discontinued || 0, n_tentative: x.n_tentative || 0,
      entp_keys: x.entp_keys || [], entps: [{ no: "-", name: x.name }], reps: (x.samples || []).map(function (n) { return { name: n }; }) };
  }
  // 끝까지 받는다. 함수마다 한 번에 주는 줄 수가 달라 다음 자리는 받은 줄 수로 센다.
  // 덜 온 채로 끝나면 실패로 친다 — 일부를 전부처럼 보이지 않는다.
  function pages(fn, args, size) {
    var rows = [], n = 0, next = function () {
      var a = {}; Object.keys(args).forEach(function (k) { a[k] = args[k]; }); a.p_limit = size; a.p_offset = rows.length;
      return call(fn, a).then(function (r) {
        if (!r) throw new Error("member: " + fn);
        var got = r.items || []; rows = rows.concat(got);
        if (rows.length >= (r.total || 0)) return { total: rows.length, as_of: r.as_of || "", recall_from: r.recall_from || "", checked: r.checked || null, fda_linked: r.fda_linked === true, items: rows };
        if (!got.length || ++n >= PAGES) throw new Error("member: " + fn);
        return next();
      });
    };
    return next();
  }
  // 한꺼번에 많이 부르지 않게 셋씩
  function few(jobs) {
    var out = [], at = 0, run = function () {
      if (at >= jobs.length) return null;
      var i = at++; return jobs[i]().then(function (v) { out[i] = v; return run(); });
    };
    return Promise.all([run(), run(), run()]).then(function () { return out; });
  }
  function foreign(c) {
    var self = abroad(c.id), STATUS = ["active", "discontinued", "tentative"];
    // 국내 회사는 개수를 먼저 받아 있는 갈래만 읽는다. 해외 회사는 세 상태를 바로 읽는다.
    return (self ? Promise.resolve(null) : call("foreign_counts_for_entp", { p_entp_key: c.id })).then(function (n) {
      if (!self && !n) throw new Error("member: foreign_counts_for_entp");
      var jobs = [], tags = [], made = (n && n.made) || {};
      function list(tag, fn, args, size) { tags.push(tag); jobs.push(function () { args.p_status = tag.status; return pages(fn, args, size); }); }
      if (self) STATUS.forEach(function (st) { list({ country: self.country, holder: c.name, own: true, status: st }, "foreign_permit_items", { p_country: self.country, p_holder_key: self.holder }, 500); });
      else [["US", n.us], ["EU", n.eu]].forEach(function (l) { ["own", "affiliates"].forEach(function (g) {
        var x = (l[1] || {})[g] || {};
        [(x.n_permits || 0) + (x.n_other || 0) + (x.n_unmarked || 0), x.n_discontinued || 0, x.n_tentative || 0].forEach(function (k, i) {
          if (k) list({ country: l[0], own: g === "own", status: STATUS[i] }, "foreign_items_for_entp", { p_entp_key: c.id, p_country: l[0], p_group: g }, 200);
        });
      }); });
      var at = jobs.length;
      ["rx", "otc"].forEach(function (k) { jobs.push(function () { return made[k] > 0 ? pages("foreign_made_items", { p_entp_key: c.id, p_rx_otc: k }, 500) : Promise.resolve({ items: [] }); }); });
      // 시그널만 실패하면 제품은 보이고 시그널은 확인하지 못한 것으로 적는다
      jobs.push(function () { return (self ? pages("foreign_signals_for_firm", { p_country: self.country, p_holder_key: self.holder }, 100) : pages("foreign_signals_for_entp", { p_entp_key: c.id }, 100)).catch(function () { return null; }); });
      return few(jobs).then(function (r) {
        return { lists: tags.map(function (t, i) { t.as_of = r[i].as_of; t.items = r[i].items; return t; }), made: { rx: r[at].items, otc: r[at + 1].items }, signals: r[at + 2] };
      });
    });
  }
  var found = {};   // 찾은 회사 — 고르면 이 줄로 등록한다
  // 허가번호가 빈 줄은 '-' 로 담는다(221 의 회사 키는 번호 칸을 비울 수 없고, 224 가 '-' 를 빈 번호로 잇는다).
  function numbers(list) {
    var seen = {};
    return (list || []).map(function (n) { return { no: n.entp_no || "-", name: n.entp_name }; }).filter(function (n) { return seen[n.no] ? false : (seen[n.no] = true); });
  }
  // quasi_on: 회사 찾기 함수가 의약외품 판을 끝까지 받았다고 알릴 때만(quasi_synced). 그 전에는 지금 문구
  function firm(x, qon) {
    return { quasi: typeof x.quasi === "number" ? x.quasi : null, quasi_on: !!qon, id: x.entp_key, name: x.entp_name, name_en: x.entp_eng_name || "", former: x.former_names || [], total: x.total, active: x.active,
      permits: x.permits !== false, maker: x.permits === false && typeof x.certs === "number", recalls: x.recalls || 0, actions: x.actions || 0,
      certs: x.certs || 0, cert_kinds: x.cert_kinds || [], consigned: typeof x.consigned === "number" ? x.consigned : null,
      entps: numbers(x.numbers),
      reps: (x.sample_items || []).map(function (n) { return { name: n }; }) };
  }
  // 회원이 담은 회사 줄은 허가번호마다 하나다("업체 키|허가번호"). 가장 나중에 담은 회사 하나로 묶는다.
  function registered(list) {
    var rows = (list || []).filter(function (m) { return m.kind === "company"; });
    if (!rows.length) return null;
    var last = rows.reduce(function (a, b) { return Date.parse(b.created_at) > Date.parse(a.created_at) ? b : a; });
    var id = last.key.split("|")[0], mine = rows.filter(function (m) { return m.key.split("|")[0] === id; });
    return { company: { id: id, name: last.label, name_en: "", former: [], reps: [],
      entps: mine.map(function (m) { return { no: m.key.split("|")[1], name: m.label }; }) }, registered_at: last.created_at };
  }
  var mine = "";   // 등록한 회사의 업체 키
  function registration() { return call("member_item_list").then(function (list) { var r = registered(list); mine = r ? r.company.id : ""; return r; }); }

  root.GRM_MEMBER_SOURCE = {
    onSession: function (cb) {
      if (!sb) { cb(null); return; }
      // 로그인 알림 안에서 바로 rpc 를 부르면 라이브러리의 잠금에 걸려 멈춘다 — 한 박자 뒤에 알린다.
      var tell = function (s) { setTimeout(function () { cb(s && s.user ? { id: s.user.id, email: s.user.email || "" } : null); }, 0); };
      sb.auth.onAuthStateChange(function (evt, s) { if (!s) { found = {}; mine = ""; } tell(s); });
    },
    searchCompanies: function (q) {
      return call("member_firm_search", { p_query: q, p_limit: 20 }).then(function (r) {
        var rows = ((r && r.items) || []).map(function (x) { return firm(x, r.quasi_synced); }).filter(function (c) {
          if (!c.entps.length) return false;
          found[c.id] = c; return true;
        });
        return rows;
      });
    },
    searchForeign: function (q) { return call("foreign_firm_find", { p_query: q, p_limit: 20 }).then(function (r) { return ((r && r.items) || []).map(overseas); }); },
    // 있으면 보이는 것 {sites, foreign, missed}. null 은 자료가 없는 것이고, 받지 못한 쪽은 missed 에 적는다 — 화면이 '없음'으로 읽히지 않게 가른다.
    extras: function (c) {
      var missed = {}, miss = function (k) { return function () { missed[k] = true; return null; }; };
      var sites = abroad(c.id) ? null : call("member_firm_search", { p_query: c.name, p_limit: 20 }).then(function (r) {
        var row = ((r && r.items) || []).filter(function (x) { return x.entp_key === c.id; })[0];
        // 찾은 20줄 안에 그 회사가 없으면 제조소가 있는지 알 수 없다 — 없다고 치지 않고 바로 읽는다
        return !row || row.permits === false && typeof row.certs === "number" ? call("member_firm_sites", { p_entp_key: c.id }) : null;
      }).catch(miss("sites"));
      return Promise.all([sites, foreign(c).catch(miss("foreign"))]).then(function (r) { return { sites: r[0], foreign: r[1], missed: missed }; });
    },
    getRegistration: registration,
    // 새 회사를 먼저 담고 앞 회사를 뺀다 — 중간에 끊겨도 등록이 사라지지 않는다.
    saveRegistration: function (id) {
      var c = found[id];
      if (!c) return Promise.reject(new Error("member: company"));
      var keys = c.entps.map(function (e) { return c.id + "|" + e.no; });
      return call("member_item_list").then(function (list) {
        var old = (list || []).filter(function (m) { return m.kind === "company" && keys.indexOf(m.key) < 0; }).map(function (m) { return m.key; });
        return call("member_item_add", { p_items: c.entps.map(function (e, i) { return { kind: "company", key: keys[i], label: c.name }; }) })
          .then(function () { return old.length ? call("member_item_remove", { p_kind: "company", p_keys: old }) : 0; });
      }).then(function () { mine = c.id; return { company: c, registered_at: new Date().toISOString() }; });
    },
    removeRegistration: function () { return call("member_data_clear").then(function () { mine = ""; return null; }); },
    listProducts: function (c) {
      if (abroad(c.id)) return Promise.resolve({ total: 0, as_of: "", rows: [] });
      var page = function (o) { return call("mfds_permit_items_for_firm", { p_entp_key: c.id, p_entp_no: null, p_limit: PAGE, p_offset: o }); };
      return page(0).then(function (first) {
        var rows = first.items || [], next = function (n) {
          if (rows.length >= first.total || n >= PAGES) return null;
          return page(n * PAGE).then(function (r) {
            if (!r.items || !r.items.length) return null;   // 덜 왔으면 화면이 받은 수와 전체 수를 함께 보인다
            rows = rows.concat(r.items); return next(n + 1);
          });
        };
        return Promise.resolve(next(1)).then(function () { return { total: first.total, as_of: (first.synced || {}).at || "", rows: rows }; });
      });
    },
    getSites: function (c) { return call("member_firm_sites", { p_entp_key: c.id }); },
    getProduct: function (seq) { return call("mfds_permit_item_detail", { p_item_seq: seq }); },
    // 253 의약외품·DMF — 고르는 회사의 업체 키로. 253 을 올리기 전에는 함수가 없어 실패하고, 화면은 그 묶음 없이 지금과 같다(data 가 null 로 받는다).
    // 의약품 목록처럼 끝까지 나눠 받는다. 다 받지 못하면 rows 가 total 보다 적고, 화면이 받은 수와 전체 수를 함께 보인다.
    listQuasi: function (c) {
      if (abroad(c.id)) return Promise.resolve(null);
      return paged(function (o) { return call("mfds_quasi_items_for_firm", { p_entp_key: c.id, p_entp_no: null, p_limit: PAGE, p_offset: o }); })
        .then(function (r) { return { total: r.first.total || 0, active: typeof r.first.active === "number" ? r.first.active : null, synced: r.first.synced || null, rows: r.rows }; });
    },
    listDmf: function (c) {
      if (abroad(c.id)) return Promise.resolve(null);
      return paged(function (o) { return call("mfds_dmf_for_firm", { p_entp_key: c.id, p_limit: PAGE, p_offset: o }); })
        .then(function (r) { return { total: r.first.total || 0, rows: r.rows }; });
    },
    // 등록한 회사는 담은 허가번호로(메일과 같은 범위), 고르는 중인 후보는 업체 키로 미리 본다.
    listSignals: function (c) { return abroad(c.id) ? Promise.resolve({ sources: [], items: [] }) : call("member_signal_list", c.id === mine ? {} : { p_entp_key: c.id }).then(function (r) { return r || { sources: [], items: [] }; }); },
    getNotes: function () {
      return call("member_note_list").then(function (list) {
        var out = {};
        (list || []).forEach(function (n) { out[n.signal] = { status: n.status, memo: n.memo, at: n.updated_at }; });
        return out;
      });
    },
    getAlerts: function () { return call("member_alert_status"); },
    // 수신 거부한 주소는 켜도 메일이 가지 않는다. 켜기 전에 묻고, 답을 듣지 못하면 켜지 않는다.
    saveAlerts: function (on, lang) {
      var open = !on ? Promise.resolve() : !sb ? Promise.reject(new Error("member: off")) :
        Promise.resolve(sb.functions.invoke("newsletter-optin", { body: { action: "status" } })).then(function (r) {
          var st = r && !r.error && r.data && r.data.ok ? r.data.status : "";
          if (st === "blocked_unsubscribed") { var e = new Error("member: blocked"); e.blocked = true; throw e; }
          if (st !== "subscribed" && st !== "none") throw new Error("member: newsletter-optin");
        });
      return open.then(function () { return call("member_alert_set", { p_enabled: on, p_lang: lang }); });
    },
    saveNote: function (sid, n) { return call("member_note_set", { p_signal: sid, p_status: n.status, p_memo: n.memo || "" }).then(function () { return true; }); }
  };
})(typeof window === "undefined" ? globalThis : window);
