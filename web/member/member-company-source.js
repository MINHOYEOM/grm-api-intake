/* 회원 화면의 실제 자료 — GRM_MEMBER_SOURCE 의 계약은 member-company-data.js 머리에 있다.
   저장 표 221(회원)·222(허가)·224·227(시그널, 회사 찾기)의 함수만 부른다. 표를 주소로 직접 부르지 않는다.
   모두 rpc 의 본문(POST)으로 보낸다 — 회사·제품·원료 이름이 주소나 접속 기록에 남지 않게 { get: true } 를 쓰지 않는다.
   알림 메일은 member_alert_status·member_alert_set 두 함수다. 켤 때만 newsletter-optin 의 읽기 전용 조회를 먼저 부른다.
   해외 허가 제품과 허가 제품이 없는 제조사의 제조소(247·250)는 화면이 DB 보다 먼저 나간다. 없는 함수를 부르면 브라우저가 콘솔에 404 를 남기므로,
   이미 있는 member_firm_search 의 답에 표시(맨 위 foreign, 줄의 certs)가 있을 때만 그 함수들을 부른다(extras).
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
  // ── 해외 허가 제품(250) ──
  // 해외 회사의 열쇠는 "US:<holder_key>" 꼴이다. 국내 업체 키에는 쌍점이 없다.
  function abroad(id) { var m = /^(US|EU):([\s\S]+)$/.exec(id || ""); return m ? { country: m[1], holder: m[2] } : null; }
  function overseas(x) {
    return { id: x.country + ":" + x.holder_key, country: x.country, name: x.name, name_en: x.name, former: [], permits: false, total: 0, active: 0, recalls: 0, actions: 0, certs: 0, cert_kinds: [], consigned: null,
      n_permits: x.n_permits || 0, n_other: x.n_other || 0, n_unmarked: x.n_unmarked || 0, n_discontinued: x.n_discontinued || 0, n_tentative: x.n_tentative || 0,
      entp_keys: x.entp_keys || [], entps: [{ no: "-", name: x.name }], reps: (x.samples || []).map(function (n) { return { name: n }; }) };
  }
  // 끝까지 받는다. 덜 온 채로 끝나면 실패로 친다 — 일부를 전부처럼 보이지 않는다.
  function pages(fn, args) {
    var rows = [], next = function (n) {
      var a = {}; Object.keys(args).forEach(function (k) { a[k] = args[k]; }); a.p_limit = PAGE; a.p_offset = n * PAGE;
      return call(fn, a).then(function (r) {
        var got = (r && r.items) || []; rows = rows.concat(got);
        if (rows.length >= (r && r.total || 0)) return { total: rows.length, as_of: (r && r.as_of) || "", items: rows };
        if (!got.length || n + 1 >= PAGES) throw new Error("member: " + fn);
        return next(n + 1);
      });
    };
    return next(0);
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
    var self = abroad(c.id), none = { total: 0, as_of: "", items: [] };
    var firms = self ? call("member_foreign_firm_search", { p_query: c.name, p_limit: 50 }).then(function (r) {
      var me = ((r && r.items) || []).filter(function (x) { return x.country === self.country && x.holder_key === self.holder; })[0];
      if (!me) throw new Error("member: member_foreign_firm_search");
      return { own: [me], affiliates: [], made: { rx: 0, otc: 0 } };
    }) : call("member_foreign_firms", { p_entp_key: c.id });
    return firms.then(function (f) {
      var jobs = [], tags = [], made = f.made || {};
      [["own", f.own], ["affiliate", f.affiliates]].forEach(function (g) { (g[1] || []).forEach(function (x) {
        [["active", (x.n_permits || 0) + (x.n_other || 0) + (x.n_unmarked || 0)], ["discontinued", x.n_discontinued], ["tentative", x.n_tentative]].forEach(function (st) {
          if (!(st[1] > 0)) return;
          tags.push({ country: x.country, holder: x.name, own: g[0] === "own" });
          jobs.push(function () { return pages("member_foreign_items", { p_country: x.country, p_holder_key: x.holder_key, p_status: st[0] }).then(function (r) { r.status = st[0]; return r; }); });
        });
      }); });
      var n = jobs.length;
      ["rx", "otc"].forEach(function (k) { jobs.push(function () { return made[k] > 0 ? pages("member_foreign_made", { p_entp_key: c.id, p_rx_otc: k }) : Promise.resolve(none); }); });
      // 시그널만 실패하면 제품은 보이고 시그널은 확인하지 못한 것으로 적는다
      jobs.push(function () { return call("member_foreign_signals", self ? { p_entp_key: null, p_country: self.country, p_holder_key: self.holder } : { p_entp_key: c.id }).catch(function () { return null; }); });
      return few(jobs).then(function (r) {
        return { lists: r.slice(0, n).map(function (x, i) { tags[i].status = x.status; tags[i].as_of = x.as_of; tags[i].items = x.items; return tags[i]; }), made: { rx: r[n].items, otc: r[n + 1].items }, signals: r[n + 2] };
      });
    });
  }
  var found = {};   // 찾은 회사 — 고르면 이 줄로 등록한다
  // 허가번호가 빈 줄은 '-' 로 담는다(221 의 회사 키는 번호 칸을 비울 수 없고, 224 가 '-' 를 빈 번호로 잇는다).
  function numbers(list) {
    var seen = {};
    return (list || []).map(function (n) { return { no: n.entp_no || "-", name: n.entp_name }; }).filter(function (n) { return seen[n.no] ? false : (seen[n.no] = true); });
  }
  function firm(x) {
    return { id: x.entp_key, name: x.entp_name, name_en: x.entp_eng_name || "", former: x.former_names || [], total: x.total, active: x.active,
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
        var rows = ((r && r.items) || []).map(firm).filter(function (c) {
          if (!c.entps.length) return false;
          found[c.id] = c; return true;
        });
        rows.foreign = !!(r && r.foreign);   // 해외 회사도 찾을 수 있다(250). 표시가 없으면 부르지 않는다
        return rows;
      });
    },
    searchForeign: function (q) { return call("member_foreign_firm_search", { p_query: q, p_limit: 20 }).then(function (r) { return ((r && r.items) || []).map(overseas); }); },
    // 있으면 보이는 것 {sites, foreign}. 함수가 없거나 실패한 쪽은 null 이고, 그때 화면은 지금 모습 그대로다.
    extras: function (c) {
      var skip = function () { return null; };
      return call("member_firm_search", { p_query: c.name, p_limit: 20 }).then(function (r) {
        var row = ((r && r.items) || []).filter(function (x) { return x.entp_key === c.id; })[0];
        return Promise.all([row && row.permits === false && typeof row.certs === "number" ? call("member_firm_sites", { p_entp_key: c.id }).catch(skip) : null, r && r.foreign ? foreign(c).catch(skip) : null]);
      }).then(function (r) { return { sites: r[0], foreign: r[1] }; });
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
